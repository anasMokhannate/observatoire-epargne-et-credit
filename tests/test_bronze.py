"""Bronze: reading workbooks and loading them, on the real AMMC files."""

import datetime as dt
import io
import struct
from pathlib import Path

import openpyxl
import pytest

from pipeline.transform.bronze import (
    CONTINUE,
    TXO,
    UnsupportedFormat,
    load_file,
    read_workbook,
    run_bronze,
    texts_from_biff,
)

FIXTURES = Path(__file__).parent / "fixtures" / "ammc"
XLS = FIXTURES / "stat_opcvm_hebdo_ammc_27-11-2026.xls"
XLSX = FIXTURES / "stat_opcvm_hebdo_ammc_04-12-2026.xlsx"


def cell(cells, row, col):
    """The (value_text, value_num) of one cell."""
    match = cells[(cells.row == row) & (cells.col == col)]
    assert len(match) == 1, f"no single cell at ({row}, {col})"
    return match.value_text.iloc[0], match.value_num.iloc[0]


# ---------------------------------------------------------------- reading


def test_xls_fixture_text_box_is_read_exactly():
    _, texts = read_workbook(XLS.read_bytes())
    assert texts == [("xls_textbox", "STATISTIQUES  OPCVM HEBDOMADAIRES AU  27/11/2026")]


def test_xls_fixture_cells():
    cells, _ = read_workbook(XLS.read_bytes())
    assert set(cells.sheet_name) == {"Français "}  # trailing space kept, as published
    assert cell(cells, 28, 1) == ("Total", pytest.approx(float("nan"), nan_ok=True))
    assert cell(cells, 28, 3) == ("815559864306.6233", 815559864306.6233)
    assert cell(cells, 28, 2) == ("637", 637.0)
    assert cell(cells, 18, 1)[0] == "Actif net par catégorie OPCVM"
    assert cell(cells, 57, 1)[0] == "Actif total"
    assert not (cells.col == 0).any()  # column A is empty
    assert cells.is_merged.any()
    assert not cells.duplicated(["sheet_index", "row", "col"]).any()


def test_xlsx_fixture_text_box_and_cells():
    cells, texts = read_workbook(XLSX.read_bytes())
    assert texts == [("xlsx_drawing", "STATISTIQUES  OPCVM HEBDOMADAIRES  AU 04/12/2026 ")]
    assert set(cells.sheet_name) == {"Français "}
    assert cells[cells.value_text == "Actif net par catégorie OPCVM"].row.tolist() == [18]
    assert cells.is_merged.any()


def test_xlsx_value_types():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "S"
    sheet["B2"], sheet["C2"], sheet["D2"] = "Montant", 637, 42.05
    sheet["B3"], sheet["C3"], sheet["D3"] = dt.datetime(2026, 11, 27), True, "  "
    sheet.merge_cells("B5:D5")
    sheet["B5"] = "Titre"
    buffer = io.BytesIO()
    book.save(buffer)

    cells, texts = read_workbook(buffer.getvalue())

    rows = sorted(cells[["row", "col", "value_text", "value_num", "is_merged"]].itertuples(index=False, name=None))
    assert [r[:3] for r in rows] == [
        (1, 1, "Montant"), (1, 2, "637"), (1, 3, "42.05"), (2, 1, "2026-11-27"), (2, 2, "TRUE"), (4, 1, "Titre"),
    ]
    assert [r[3] for r in rows][1:3] == [637.0, 42.05]
    assert [r[4] for r in rows] == [False] * 5 + [True]
    assert texts == []


@pytest.mark.parametrize("data", [b"<html>404</html>", b"%PDF-1.4", b"", b"a;b\n1;2"])
def test_non_workbook_is_refused(data):
    with pytest.raises(UnsupportedFormat):
        read_workbook(data)


def biff(kind: int, payload: bytes) -> bytes:
    """One BIFF record: type, length, then the bytes."""
    return struct.pack("<HH", kind, len(payload)) + payload


def txo(length: int) -> bytes:
    """A TXO record announcing `length` characters (bytes 10-11)."""
    return biff(TXO, b"\x00" * 10 + struct.pack("<H", length) + b"\x00" * 6)


def test_texts_from_biff_latin1_utf16_and_split_text():
    runs = biff(CONTINUE, b"\x00" * 16)  # formatting runs that follow a text: ignored
    stream = (
        biff(0x0809, b"\x00" * 8)  # unrelated record
        + txo(4) + biff(CONTINUE, b"\x00" + "Café".encode("latin-1")) + runs
        + txo(3) + biff(CONTINUE, b"\x01" + "€ur".encode("utf-16-le")) + runs
        + txo(6) + biff(CONTINUE, b"\x00abc") + biff(CONTINUE, b"\x01" + "déf".encode("utf-16-le")) + runs
        + txo(0)  # empty text box
    )
    assert texts_from_biff(stream) == ["Café", "€ur", "abcdéf"]


# ---------------------------------------------------------------- loading


def counts(db, file_id):
    """(cells, texts) rows stored for a file."""
    return tuple(
        db.execute(f"SELECT count(*) FROM bronze.{table} WHERE file_id = %s", (file_id,)).fetchone()[0]
        for table in ("cells", "texts")
    )


def test_load_file_is_idempotent(db):
    assert load_file(db, "fx", XLS) == "ok"
    first = counts(db, "fx")
    assert load_file(db, "fx", XLS) == "ok"

    assert counts(db, "fx") == first == (198, 1)
    assert db.execute("SELECT status, error, cell_count FROM bronze.files").fetchall() == [("ok", None, 198)]
    value = db.execute(
        "SELECT value_num FROM bronze.cells WHERE file_id = 'fx' AND row = 28 AND col = 3"
    ).fetchone()
    assert value == (815559864306.6233,)
    text = db.execute("SELECT source, text FROM bronze.texts WHERE file_id = 'fx'").fetchone()
    assert text == ("xls_textbox", "STATISTIQUES  OPCVM HEBDOMADAIRES AU  27/11/2026")


def test_non_workbook_is_recorded_as_error(db, tmp_path):
    page = tmp_path / "error.xls"
    page.write_bytes(b"<!DOCTYPE html><html>Service unavailable</html>")

    assert load_file(db, "page", page) == "error"

    status, error, count = db.execute("SELECT status, error, cell_count FROM bronze.files").fetchone()
    assert (status, count) == ("error", None)
    assert error == "UnsupportedFormat: not a workbook: detected format is html"
    assert counts(db, "page") == (0, 0)


def test_a_file_that_becomes_unreadable_loses_its_old_rows(db, tmp_path):
    path = tmp_path / "f.xls"
    path.write_bytes(XLS.read_bytes())
    load_file(db, "f", path)
    path.write_bytes(b"garbage")
    assert load_file(db, "f", path) == "error"
    assert counts(db, "f") == (0, 0)


def add_manifest(db, file_id, local_path, is_new_content=True):
    db.execute(
        "INSERT INTO raw.manifest (file_id, resource_name, local_path, is_new_content, downloaded_at)"
        " VALUES (%s, %s, %s, %s, now())",
        (file_id, f"{file_id}.xls", local_path, is_new_content),
    )
    db.commit()


def test_run_bronze_loads_new_files_only_and_retries_errors(db, tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.xls").write_bytes(XLS.read_bytes())
    (tmp_path / "a" / "y.xlsx").write_bytes(XLSX.read_bytes())
    add_manifest(db, "x", "a/x.xls")
    add_manifest(db, "x", "a/x.xls", is_new_content=False)  # same bytes seen again: loaded once
    add_manifest(db, "y", "a/y.xlsx")
    add_manifest(db, "gone", "a/missing.xls")
    quiet = {"log": lambda _: None}

    first = run_bronze(db, tmp_path, **quiet)
    assert first.ok == 2
    assert len(first.errors) == 1 and first.errors[0].startswith("gone.xls: FileNotFoundError")

    second = run_bronze(db, tmp_path, **quiet)  # only the file in error is tried again
    assert (second.ok, len(second.errors)) == (0, 1)

    rebuilt = run_bronze(db, tmp_path, rebuild=True, **quiet)
    assert (rebuilt.ok, len(rebuilt.errors)) == (2, 1)
    assert counts(db, "x") == (198, 1)
