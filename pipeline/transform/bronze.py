"""Bronze layer: copy every cell and every text box of each raw file into Postgres, as is.

Nothing is interpreted here: no table is located and no label is mapped. Keeping a faithful copy
means the parsers (milestone 4) can be changed and re-run without reopening thousands of
spreadsheets, and with plain SQL or Spark instead of Excel libraries. Spark cannot read `.xls`,
which is the other reason this step is plain Python.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import struct
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

import openpyxl
import pandas as pd
import psycopg
import xlrd
from xlrd.compdoc import CompDoc

from ..config import RAW_DIR
from ..raw_ingestion.fileformat import detect_format
from ..warehouse import copy_dataframe

CELL_COLUMNS = ["sheet_name", "sheet_index", "row", "col", "value_text", "value_num", "is_merged"]

# BIFF record types (BIFF is the binary format inside .xls files)
TXO = 0x01B6  # a text object: text box, shape text or comment; holds the text length
CONTINUE = 0x003C  # continuation of the previous record; after a TXO it holds the characters

DRAWING_NS = {
    "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
}


class UnsupportedFormat(ValueError):
    """The file is not a workbook this layer can read (web page, PDF, zip archive...)."""


# ---------------------------------------------------------------- reading cells


def _text_of_number(value: float) -> str:
    """Text for a numeric cell: `637.0` -> `"637"`, `42.05` -> `"42.05"`.

    `repr` gives the shortest text that converts back to the exact same float, so no digit is
    invented or lost.
    """
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _clean_text(value: str) -> str | None:
    """Text without NUL characters (Postgres refuses them), or None if only blanks remain."""
    value = value.replace("\x00", "")
    return value if value.strip() else None


def _xls_cells(data: bytes) -> list[tuple]:
    """Non-empty cells of an `.xls` file, as tuples in the order of CELL_COLUMNS.

    `formatting_info=True` is required for xlrd to report merged areas. Dates are stored in
    Excel as day numbers; xlrd's cell type tells them apart and they are written as ISO text.
    """
    book = xlrd.open_workbook(file_contents=data, formatting_info=True, logfile=io.StringIO())
    rows = []
    for index, sheet in enumerate(book.sheets()):
        merged = {
            (r, c)
            for r_lo, r_hi, c_lo, c_hi in sheet.merged_cells
            for r in range(r_lo, r_hi)
            for c in range(c_lo, c_hi)
        }
        for r in range(sheet.nrows):
            for c, cell in enumerate(sheet.row(r)):
                text, num = None, None
                if cell.ctype == xlrd.XL_CELL_TEXT:
                    text = _clean_text(cell.value)
                elif cell.ctype == xlrd.XL_CELL_NUMBER:
                    num = float(cell.value)
                    text = _text_of_number(num)
                elif cell.ctype == xlrd.XL_CELL_DATE:
                    moment = xlrd.xldate_as_datetime(cell.value, book.datemode)
                    text = moment.date().isoformat() if moment.time() == dt.time() else moment.isoformat()
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    text = "TRUE" if cell.value else "FALSE"
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    text = xlrd.error_text_from_code.get(cell.value, "#ERROR")
                if text is not None:
                    rows.append((sheet.name, index, r, c, text, num, (r, c) in merged))
    return rows


def _xlsx_cells(data: bytes) -> list[tuple]:
    """Non-empty cells of an `.xlsx` file, as tuples in the order of CELL_COLUMNS.

    `data_only=True` returns the value Excel last calculated for a formula, not the formula
    itself. openpyxl numbers its rows and columns from 1; they are shifted to start at 0, as xlrd
    does, so both formats give the same positions.
    """
    book = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    rows = []
    for index, sheet in enumerate(book.worksheets):
        merged = {
            (r - 1, c - 1)
            for area in sheet.merged_cells.ranges
            for r in range(area.min_row, area.max_row + 1)
            for c in range(area.min_col, area.max_col + 1)
        }
        for line in sheet.iter_rows():
            for cell in line:
                value, num = cell.value, None
                if value is None:
                    continue
                if isinstance(value, bool):  # checked first: in Python, True is also an int
                    text = "TRUE" if value else "FALSE"
                elif isinstance(value, int | float):
                    num = float(value)
                    text = _text_of_number(num)
                elif isinstance(value, dt.datetime):
                    text = value.date().isoformat() if value.time() == dt.time() else value.isoformat()
                elif isinstance(value, dt.date | dt.time):
                    text = value.isoformat()
                else:
                    text = _clean_text(str(value))
                if text is not None:
                    r, c = cell.row - 1, cell.column - 1
                    rows.append((sheet.title, index, r, c, text, num, (r, c) in merged))
    return rows


# ---------------------------------------------------------------- reading text boxes


def texts_from_biff(stream: bytes) -> list[str]:
    """Texts of the text objects found in the BIFF stream of an `.xls` file.

    An `.xls` file is a sequence of records, each starting with its type and its length (two
    little-endian 16-bit numbers, `<HH`). A text box is a TXO record whose bytes 10-11 give the
    number of characters, followed by CONTINUE records holding them. Each CONTINUE starts with a
    flag byte: bit 0 set means 2 bytes per character (UTF-16), otherwise 1 byte (Latin-1). Long
    texts are split over several CONTINUE records; reading stops once all characters are read,
    so the CONTINUE that follows (formatting runs) is ignored.
    """
    texts, pos = [], 0
    while pos + 4 <= len(stream):
        kind, length = struct.unpack_from("<HH", stream, pos)
        record = stream[pos + 4 : pos + 4 + length]
        pos += 4 + length
        if kind != TXO or len(record) < 12:
            continue
        remaining = struct.unpack_from("<H", record, 10)[0]
        parts = []
        while remaining > 0 and pos + 4 <= len(stream):
            kind, length = struct.unpack_from("<HH", stream, pos)
            if kind != CONTINUE or length == 0:
                break
            flag, chars = stream[pos + 4], stream[pos + 5 : pos + 4 + length]
            pos += 4 + length
            width = 2 if flag & 1 else 1
            take = min(remaining, len(chars) // width)
            parts.append(chars[: take * width].decode("utf-16-le" if width == 2 else "latin-1"))
            remaining -= take
        text = _clean_text("".join(parts))
        if text is not None:
            texts.append(text)
    return texts


def _xls_texts(data: bytes) -> list[str]:
    """Text boxes of an `.xls` file.

    An `.xls` is itself a small file system (OLE2); the workbook lives in its stream named
    `Workbook`, or `Book` in files older than Excel 97. xlrd's CompDoc reads that container.
    """
    container = CompDoc(data, logfile=io.StringIO())
    stream = container.get_named_stream("Workbook") or container.get_named_stream("Book")
    return texts_from_biff(stream) if stream else []


def _xlsx_texts(data: bytes) -> list[str]:
    """Text boxes of an `.xlsx` file, read from its drawing parts (`xl/drawings/*.xml`).

    Each shape (`xdr:sp`) gives one text. Inside it, the pieces of a paragraph (`a:t`) are joined
    as they are, and paragraphs are separated by a line break. The AMMC title is split in two
    pieces, `STATISTIQUES OPCVM HEBDOMADAIRES` and `  AU 03/06/2016`, which must not be glued.
    """
    texts = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        parts = sorted(n for n in archive.namelist() if re.fullmatch(r"xl/drawings/[^/]+\.xml", n))
        for name in parts:
            root = ElementTree.fromstring(archive.read(name))
            for shape in root.iter(f"{{{DRAWING_NS['xdr']}}}sp"):
                paragraphs = [
                    "".join(t.text or "" for t in p.iter(f"{{{DRAWING_NS['a']}}}t"))
                    for p in shape.iter(f"{{{DRAWING_NS['a']}}}p")
                ]
                text = _clean_text("\n".join(paragraphs))
                if text is not None:
                    texts.append(text)
    return texts


def read_workbook(data: bytes) -> tuple[pd.DataFrame, list[tuple[str, str]]]:
    """Read every non-empty cell and every text box of a workbook.

    Input: the file content. The reader is chosen from the real format, never from the name.
    Output: a DataFrame with the columns of CELL_COLUMNS (row and col start at 0), and a list of
    (source, text) pairs where source is `xls_textbox` or `xlsx_drawing`.
    Raises UnsupportedFormat for anything other than `xls` or `xlsx`, and the readers' own errors
    for a damaged workbook.
    """
    kind = detect_format(data)
    if kind == "xls":
        rows, texts = _xls_cells(data), [("xls_textbox", t) for t in _xls_texts(data)]
    elif kind == "xlsx":
        rows, texts = _xlsx_cells(data), [("xlsx_drawing", t) for t in _xlsx_texts(data)]
    else:
        raise UnsupportedFormat(f"not a workbook: detected format is {kind}")
    cells = pd.DataFrame(rows, columns=CELL_COLUMNS).astype(
        {"sheet_index": "int32", "row": "int32", "col": "int32", "value_num": "float64", "is_merged": bool}
    )
    return cells, texts


# ---------------------------------------------------------------- loading


def load_file(conn: psycopg.Connection, file_id: str, path: Path) -> str:
    """Replace the bronze rows of one file and record the outcome in bronze.files.

    Inputs: an open connection, the file's id (its SHA-256) and its path on disk.
    Output: `ok`, or `error` if the file could not be read; the message is then kept in
    bronze.files.error. Old rows are deleted first, so loading a file twice gives the same rows
    as loading it once. Does not commit: `run_bronze` commits each file.
    """
    conn.execute("DELETE FROM bronze.cells WHERE file_id = %s", (file_id,))
    conn.execute("DELETE FROM bronze.texts WHERE file_id = %s", (file_id,))
    try:
        cells, texts = read_workbook(path.read_bytes())
    except Exception as exc:  # noqa: BLE001 (an unreadable file is recorded, never fatal)
        status, error, count = "error", f"{type(exc).__name__}: {exc}", None
    else:
        copy_dataframe(conn, cells.assign(file_id=file_id), "bronze.cells")
        copy_dataframe(
            conn, pd.DataFrame(texts, columns=["source", "text"]).assign(file_id=file_id), "bronze.texts"
        )
        status, error, count = "ok", None, len(cells)
    conn.execute(
        "INSERT INTO bronze.files (file_id, status, error, cell_count, processed_at)"
        " VALUES (%s, %s, %s, %s, %s)"
        " ON CONFLICT (file_id) DO UPDATE SET status = EXCLUDED.status, error = EXCLUDED.error,"
        " cell_count = EXCLUDED.cell_count, processed_at = EXCLUDED.processed_at",
        (file_id, status, error, count, dt.datetime.now(dt.UTC).replace(tzinfo=None)),
    )
    return status


@dataclass
class BronzeSummary:
    """Outcome of a bronze run: files read, and one message per file that could not be read."""

    ok: int = 0
    errors: list[str] = field(default_factory=list)


def run_bronze(
    conn: psycopg.Connection,
    raw_dir: Path = RAW_DIR,
    rebuild: bool = False,
    log: Callable[[str], None] = print,
) -> BronzeSummary:
    """Load into bronze every stored raw file that is not loaded yet.

    Inputs: an open connection; the raw folder; `rebuild=True` to reload every file, for example
    after changing how cells are read; a function that prints progress.
    Output: a BronzeSummary. Files in error are tried again on every run, since the cause may
    have been fixed. Each file is committed on its own, so an interrupted run keeps its work.
    """
    files = conn.execute(
        "SELECT DISTINCT ON (m.file_id) m.file_id, m.local_path, m.resource_name FROM raw.manifest m"
        " WHERE m.is_new_content AND (%s OR NOT EXISTS ("
        "   SELECT 1 FROM bronze.files b WHERE b.file_id = m.file_id AND b.status = 'ok'))"
        " ORDER BY m.file_id, m.downloaded_at",
        (rebuild,),
    ).fetchall()
    summary = BronzeSummary()
    for file_id, local_path, resource_name in files:
        status = load_file(conn, file_id, raw_dir / local_path)
        conn.commit()
        if status == "ok":
            summary.ok += 1
        else:
            (error,) = conn.execute("SELECT error FROM bronze.files WHERE file_id = %s", (file_id,)).fetchone()
            summary.errors.append(f"{resource_name}: {error}")
            log(f"error   {resource_name}: {error}")
    log(f"{len(files)} files to load: {summary.ok} read, {len(summary.errors)} unreadable")
    return summary
