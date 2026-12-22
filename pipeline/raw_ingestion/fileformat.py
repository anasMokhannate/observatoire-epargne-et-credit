"""Recognise what a downloaded file really is from its first bytes.

The format declared on the portal is typed by hand and cannot be trusted, and a broken link
often returns an HTML error page instead of a spreadsheet. The bytes are the only proof.
"""

from __future__ import annotations

import io
import zipfile

OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # container of old Office files, .xls included
ZIP_MAGIC = b"PK\x03\x04"
PDF_MAGIC = b"%PDF-"


def detect_format(data: bytes) -> str:
    """Return the real format of a file: `xls`, `xlsx`, `zip`, `html`, `pdf` or `unknown`.

    Input: the whole file content.

    - `xls`: starts with the OLE2 signature, the container of Excel 97-2003 files.
    - `xlsx`: a zip archive holding `xl/workbook.xml`. An `.xlsx` is a zip of XML files. The list
      of files inside is read rather than searched for in the first bytes, so a Word `.docx`
      (also a zip of XML files) is not mistaken for a workbook.
    - `zip`: any other zip archive, including a damaged one.
    - `html`: a web page, possibly after spaces or a byte order mark.
    - `pdf`, or `unknown` for anything else, including an empty file.
    """
    if data.startswith(OLE2_MAGIC):
        return "xls"
    if data.startswith(ZIP_MAGIC):
        try:
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        except zipfile.BadZipFile:
            return "zip"
        return "xlsx" if "xl/workbook.xml" in names else "zip"
    if data.startswith(PDF_MAGIC):
        return "pdf"
    start = data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if start.startswith((b"<!doctype html", b"<html")):
        return "html"
    return "unknown"
