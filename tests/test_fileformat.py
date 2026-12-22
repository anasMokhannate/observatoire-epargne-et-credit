"""Real format from the bytes, whatever the portal declares."""

import io
import zipfile

import openpyxl
import pytest

from pipeline.raw_ingestion.fileformat import OLE2_MAGIC, detect_format


def xlsx_bytes() -> bytes:
    """A real, minimal .xlsx made by openpyxl."""
    buffer = io.BytesIO()
    openpyxl.Workbook().save(buffer)
    return buffer.getvalue()


def zip_bytes(name: str) -> bytes:
    """A zip archive containing one file called `name`."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(name, "x")
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (OLE2_MAGIC + b"\x00" * 100, "xls"),
        (xlsx_bytes(), "xlsx"),
        (zip_bytes("word/document.xml"), "zip"),
        (b"PK\x03\x04 cut short", "zip"),
        (b"%PDF-1.7 ...", "pdf"),
        (b"\xef\xbb\xbf\n  <!DOCTYPE html><html>", "html"),
        (b"<HTML><body>404</body></HTML>", "html"),
        (b"a;b;c\n1;2;3\n", "unknown"),
        (b"", "unknown"),
    ],
    ids=["xls", "xlsx", "other-zip", "damaged-zip", "pdf", "html-with-bom", "html-upper", "csv", "empty"],
)
def test_detect_format(data, expected):
    assert detect_format(data) == expected
