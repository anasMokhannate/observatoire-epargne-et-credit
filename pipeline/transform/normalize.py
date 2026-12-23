"""Turn the text and numbers found in spreadsheets into comparable values.

Publishers type labels by hand: accents, capitals, double spaces and footnote digits vary from
one week to the next. Comparing normalised text makes the parsers robust to that noise without
guessing anything.
"""

from __future__ import annotations

import math
import re
import unicodedata

MISSING_MARKERS = {"", "-", "--", "n.d.", "n.d", "nd"}


def norm(text: object) -> str:
    """Text reduced to what matters for comparison: no accents, lower case, single spaces.

    Input: any value (None and NaN give ""). Output: e.g. `"  Diversifiés\\xa0 "` -> `"diversifies"`.
    NFKD splits a letter from its accent (`é` -> `e` + accent mark), so the marks can be dropped;
    it also turns non-breaking spaces into ordinary ones.
    """
    if text is None or (isinstance(text, float) and math.isnan(text)):
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(without_accents.split()).lower()


def label_key(text: object) -> str:
    """`norm` plus removal of trailing footnote digits: `"Obligations CT2"` -> `"obligations ct"`.

    The AMMC marks footnotes by appending a digit to the label. This is the key looked up in
    seeds/fund_category_map.csv.
    """
    return re.sub(r"\s*\d+$", "", norm(text))


def slug(text: object) -> str:
    """Identifier made of `a-z`, `0-9` and `_`: `"Valeurs cotées (VC)"` -> `"valeurs_cotees_vc"`."""
    return re.sub(r"[^a-z0-9]+", "_", norm(text)).strip("_")


def parse_number(value_text: object, value_num: object = None) -> float | None:
    """The number a cell holds, or None if the cell says the value is missing.

    Inputs: the cell's text and, if the spreadsheet stored a number, that number.
    - A stored number wins: it is exact, while the text may be rounded for display.
    - Otherwise the text is read in French or English style: `"1 234,56"`, `"1.234,5"`,
      `"-2,15 %"`, `"1234.56"`. When both `,` and `.` appear, the last one is the decimal mark.
    - `-`, empty text and `n.d.` (*non disponible*) give None.
    Raises ValueError for text that is not a number: a label where a number is expected means
    the layout is not what the parser thinks, and guessing would hide that.
    """
    if value_num is not None and not (isinstance(value_num, float) and math.isnan(value_num)):
        return float(value_num)
    if value_text is None or (isinstance(value_text, float) and math.isnan(value_text)):
        return None
    text = str(value_text).strip().lower()
    if text in MISSING_MARKERS:
        return None
    cleaned = re.sub(r"[\s\u00a0\u202f%]", "", text)
    if "," in cleaned and "." in cleaned:
        thousands = "." if cleaned.rfind(",") > cleaned.rfind(".") else ","
        cleaned = cleaned.replace(thousands, "")
    elif cleaned.count(".") > 1:
        cleaned = cleaned.replace(".", "")  # "1.234.567": dots can only separate thousands
    cleaned = cleaned.replace(",", ".")
    if not re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)", cleaned):
        raise ValueError(f"not a number: {value_text!r}")
    return float(cleaned)
