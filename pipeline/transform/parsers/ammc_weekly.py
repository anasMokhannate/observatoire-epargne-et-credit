"""Parser for the AMMC weekly OPCVM statistics (layout: PROJECT_BRIEF section 6, docs/phase0_findings.md).

Input: the bronze cells and text boxes of one file. Output: one row per fund category and one
row per asset line, for the week of the file.

Tables are located by their title text and columns by their header label, never by fixed
position. Anything unexpected raises LayoutError so the file is quarantined, not guessed.
This module reads no file and no database, so it can be tested on its own and run inside Spark.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from ...config import SEEDS_DIR
from ..normalize import label_key, norm, parse_number, slug
from . import LayoutError

TITLE_NET_ASSETS = "actif net par categorie opcvm"
TITLE_INDICES = "indices de performance"
TITLE_ASSETS = "actif total par categorie de valeurs"
TITLE_FLOWS = "souscriptions et rachats par categorie opcvm"

NET_ASSETS_HEADERS = {
    "nombre opcvm": "fund_count",
    "montant": "net_assets_mad",
    "structure": "share_pct_pub",
    "variation hebdomadaire": "chg_week_pct_pub",
    "variation mensuelle": "chg_month_pct_pub",
    "variation annuelle": "chg_year_pct_pub",
}
INDEX_HEADERS = {
    "indices": "perf_index",
    "variation hebdomadaire": "idx_chg_week_pct_pub",
    "variation mensuelle": "idx_chg_month_pct_pub",
    "variation annuelle": "idx_chg_year_pct_pub",
}
ASSET_HEADERS = {
    "montant": "amount_mad",
    "structure": "share_pct_pub",
    "variation hebdomadaire": "chg_week_pct_pub",
    "variation mensuelle": "chg_month_pct_pub",
    "variation annuelle": "chg_year_pct_pub",
}
FLOW_ROWS = {"volume de souscriptions": "subscriptions_mad", "volume de rachats": "redemptions_mad"}

CATEGORY_COLUMNS = [
    "as_of_date", "category_code", "category_label_raw", "fund_count", "net_assets_mad", "share_pct_pub",
    "chg_week_pct_pub", "chg_month_pct_pub", "chg_year_pct_pub", "perf_index", "idx_chg_week_pct_pub",
    "idx_chg_month_pct_pub", "idx_chg_year_pct_pub", "subscriptions_mad", "redemptions_mad", "source_row",
]
ASSET_COLUMNS = [
    "as_of_date", "line_code", "parent_code", "line_label_raw", "amount_mad", "share_pct_pub",
    "chg_week_pct_pub", "chg_month_pct_pub", "chg_year_pct_pub", "source_row",
]

DATE_IN_TEXT = re.compile(r"hebdomadaires?\s+au\s+(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})")
DATE_IN_NAME = re.compile(r"(?<!\d)(\d{2})[-_.]?(\d{2})[-_.]?(20\d{2})(?!\d)")


@dataclass
class ParsedWeek:
    """Everything read from one weekly file.

    `categories` has the columns of CATEGORY_COLUMNS (the `total` row included) and `assets`
    those of ASSET_COLUMNS. The caller adds `file_id`; `sheet_name` and `date_source` are here.
    """

    as_of_date: date
    date_source: str  # 'textbox' or 'filename'
    sheet_name: str
    categories: pd.DataFrame
    assets: pd.DataFrame


def load_category_map(path: Path = SEEDS_DIR / "fund_category_map.csv") -> dict[str, str]:
    """Read the seed that maps normalised AMMC labels to category codes: `{"obligations ct": "oct", ...}`."""
    with open(path, encoding="utf-8") as f:
        return {row["label_key"]: row["category_code"] for row in csv.DictReader(f)}


# ---------------------------------------------------------------- dates


def date_from_texts(texts: list[str]) -> date | None:
    """Date of the title text box, e.g. `STATISTIQUES OPCVM HEBDOMADAIRES AU 27/11/2026` -> 2026-11-27.

    Input: the text boxes of the file. Output: the first date found, or None. A match that is not
    a real date (31/02) counts as no date, so the file name can still be used.
    """
    for text in texts:
        m = DATE_IN_TEXT.search(norm(text))
        if m:
            d, mth, y = map(int, m.groups())
            try:
                return date(y, mth, d)
            except ValueError:
                return None
    return None


def date_from_name(name: str | None) -> date | None:
    """Date in a file name: `02-01-2026`, `02012026`, `15.05.2020`... Day comes first, then month.

    The year must start with 20, and the digits must not be part of a longer number.
    """
    if not name:
        return None
    m = DATE_IN_NAME.search(name)
    if not m:
        return None
    d, mth, y = map(int, m.groups())
    try:
        return date(y, mth, d)
    except ValueError:
        return None


def resolve_as_of_date(texts: list[str], resource_name: str | None) -> tuple[date, str]:
    """Week of the file and where it was found: (`date`, `textbox` or `filename`).

    The text box wins, since it is inside the file; the name is a fallback. If both exist and
    disagree, nobody can tell which is right, so the file is quarantined.
    """
    in_text, in_name = date_from_texts(texts), date_from_name(resource_name)
    if in_text and in_name and in_text != in_name:
        raise LayoutError(f"as-of date mismatch: text box says {in_text}, file name says {in_name}")
    if in_text:
        return in_text, "textbox"
    if in_name:
        return in_name, "filename"
    raise LayoutError("no as-of date found in text boxes or file name")


# ---------------------------------------------------------------- grid helpers


class Grid:
    """Cells of one sheet, addressable by (row, col)."""

    def __init__(self, cells: pd.DataFrame):
        """Index the cells by position. Input: bronze cells of one sheet."""
        self.text: dict[tuple[int, int], str] = {}
        self.num: dict[tuple[int, int], float | None] = {}
        for r, c, t, n in cells[["row", "col", "value_text", "value_num"]].itertuples(index=False):
            self.text[(r, c)] = t
            self.num[(r, c)] = None if pd.isna(n) else float(n)
        self.max_row = max((r for r, _ in self.text), default=-1)

    def row_cells(self, r: int) -> list[tuple[int, str]]:
        """(column, text) of the non-blank cells of row `r`, left to right."""
        return sorted((c, t) for (rr, c), t in self.text.items() if rr == r and norm(t))

    def find_title(self, title: str, start: int = 0) -> int:
        """First row, from `start`, with a cell whose normalised text starts with `title`."""
        for r in range(start, self.max_row + 1):
            if any(norm(t).startswith(title) for _, t in self.row_cells(r)):
                return r
        raise LayoutError(f"table title not found: '{title}'")

    def find_header(self, after: int, first_label: str = "categorie", within: int = 5) -> tuple[int, int]:
        """(row, column) of the cell reading `first_label` within `within` rows from `after`.

        That cell starts the header row, and its column holds the row labels.
        """
        for r in range(after, min(after + within, self.max_row) + 1):
            for c, t in self.row_cells(r):
                if norm(t) == first_label:
                    return r, c
        raise LayoutError(f"header row with '{first_label}' not found after row {after}")

    def number(self, r: int, c: int) -> float | None:
        """Number in cell (r, c), None if blank or marked missing; LayoutError if it holds a label."""
        try:
            return parse_number(self.text.get((r, c)), self.num.get((r, c)))
        except ValueError as exc:
            raise LayoutError(f"cell ({r}, {c}): {exc}") from None


def _header_columns(grid: Grid, header_row: int, wanted: dict[str, str], table: str) -> dict[str, int]:
    """Column of each wanted header: `{"net_assets_mad": 3, ...}`. A missing header is a LayoutError."""
    found = {norm(t): c for c, t in grid.row_cells(header_row)}
    missing = [h for h in wanted if h not in found]
    if missing:
        raise LayoutError(f"{table}: missing header(s) {missing}; found {sorted(found)}")
    return {field: found[h] for h, field in wanted.items()}


def _category_rows(grid: Grid, header_row: int, label_col: int, cat_map: dict[str, str], table: str,
                   stop_at_total: bool) -> list[tuple[int, str, str]]:
    """(row, category_code, raw label) for consecutive rows below the header.

    Reading stops at a blank label, or after the `total` row when `stop_at_total`. An unknown
    label raises LayoutError, except after at least one category in a table without a total,
    where it is a footnote.
    """
    rows, r = [], header_row + 1
    while r <= grid.max_row:
        raw = grid.text.get((r, label_col))
        key = label_key(raw)
        if not key:
            break
        if key not in cat_map:
            if rows and not stop_at_total:
                break  # footnotes after the last category (e.g. '1 les indices tiennent compte…')
            raise LayoutError(f"{table}: unknown category label '{raw}' at row {r}")
        rows.append((r, cat_map[key], raw.strip()))
        r += 1
        if stop_at_total and cat_map[key] == "total":
            break
    if not rows:
        raise LayoutError(f"{table}: no category rows found")
    return rows


# ---------------------------------------------------------------- tables


def _parse_net_assets(grid: Grid, cat_map: dict[str, str]) -> pd.DataFrame:
    """Table 1: fund count, net assets, share and changes, one row per category plus `total`."""
    title = grid.find_title(TITLE_NET_ASSETS)
    hdr, label_col = grid.find_header(title + 1)
    cols = _header_columns(grid, hdr, NET_ASSETS_HEADERS, "net assets")
    out = []
    for r, code, raw in _category_rows(grid, hdr, label_col, cat_map, "net assets", stop_at_total=True):
        rec = {"category_code": code, "category_label_raw": raw, "source_row": r}
        rec.update({field: grid.number(r, c) for field, c in cols.items()})
        out.append(rec)
    if not any(rec["category_code"] == "total" for rec in out):
        raise LayoutError("net assets: no total row")
    return pd.DataFrame(out)


def _parse_indices(grid: Grid, cat_map: dict[str, str]) -> pd.DataFrame:
    """Table 2: performance index and its changes. No row for `contractuel` nor `total`."""
    title = grid.find_title(TITLE_INDICES)
    hdr, label_col = grid.find_header(title + 1)
    cols = _header_columns(grid, hdr, INDEX_HEADERS, "indices")
    out = []
    for r, code, _raw in _category_rows(grid, hdr, label_col, cat_map, "indices", stop_at_total=False):
        rec = {"category_code": code}
        rec.update({field: grid.number(r, c) for field, c in cols.items()})
        out.append(rec)
    return pd.DataFrame(out)


def _parse_flows(grid: Grid, cat_map: dict[str, str]) -> pd.DataFrame:
    """Table 4: subscriptions and redemptions. Transposed: categories are columns, measures rows."""
    title = grid.find_title(TITLE_FLOWS)
    hdr, label_col = grid.find_header(title, within=3)
    # Categories are columns here. Unlabelled columns are ignored on purpose:
    # the 2026 layout has a stray value under no header.
    cat_cols = {}
    for c, t in grid.row_cells(hdr):
        if c == label_col:
            continue
        key = label_key(t)
        if key not in cat_map:
            raise LayoutError(f"flows: unknown category column '{t}'")
        cat_cols[cat_map[key]] = c
    measure_rows = {}
    for r in range(hdr + 1, min(hdr + 6, grid.max_row) + 1):
        key = norm(grid.text.get((r, label_col)))
        if key in FLOW_ROWS:
            measure_rows[FLOW_ROWS[key]] = r
    if set(measure_rows) != set(FLOW_ROWS.values()):
        raise LayoutError(f"flows: expected rows {sorted(FLOW_ROWS)}, found {sorted(measure_rows)}")
    return pd.DataFrame(
        [{"category_code": code, **{m: grid.number(r, c) for m, r in measure_rows.items()}}
         for code, c in cat_cols.items()]
    )


def _parse_assets(grid: Grid) -> pd.DataFrame:
    """Table 3: total assets by type of security, all funds together.

    `VC ...` lines belong to `Valeurs cotées`, `VNC ...` lines to `Valeurs non cotées`; the other
    lines have no parent. The table must end with `Actif total`.
    """
    title = grid.find_title(TITLE_ASSETS)
    hdr, label_col = grid.find_header(title + 1)
    cols = _header_columns(grid, hdr, ASSET_HEADERS, "assets")
    out, parent, r = [], None, hdr + 1
    while r <= grid.max_row:
        raw = grid.text.get((r, label_col))
        key = norm(raw)
        if not key:
            break
        code = slug(raw)
        if key.startswith(("valeurs cotees", "valeurs non cotees")):
            parent_code, parent = None, code
        elif key.startswith(("vc ", "vnc ")):
            parent_code = parent
        else:
            parent_code, parent = None, None
        rec = {"line_code": code, "parent_code": parent_code, "line_label_raw": raw.strip(), "source_row": r}
        rec.update({field: grid.number(r, c) for field, c in cols.items()})
        out.append(rec)
        r += 1
        if key == "actif total":
            break
    if not out or out[-1]["line_code"] != "actif_total":
        raise LayoutError("assets: table does not end with 'Actif total'")
    return pd.DataFrame(out)


# ---------------------------------------------------------------- entry point


def parse(cells: pd.DataFrame, texts: list[str], resource_name: str | None,
          cat_map: dict[str, str] | None = None) -> ParsedWeek:
    """Parse one AMMC weekly file from its bronze cells and text boxes.

    Inputs: the cells (bronze columns, any number of sheets), the text boxes, the file's display
    name (date fallback), and optionally the category map (read from the seed when omitted).
    Output: a ParsedWeek. Raises LayoutError for anything unexpected.
    The sheet is the only one holding the net-assets title, so extra sheets are tolerated.
    """
    cat_map = cat_map or load_category_map()
    sheets = cells.groupby("sheet_index")
    candidates = [g for _, g in sheets if g["value_text"].map(norm).str.startswith(TITLE_NET_ASSETS).any()]
    if len(candidates) != 1:
        raise LayoutError(f"expected one sheet with '{TITLE_NET_ASSETS}', found {len(candidates)}")
    sheet = candidates[0]
    grid = Grid(sheet)
    as_of, date_source = resolve_as_of_date(texts, resource_name)

    cats = _parse_net_assets(grid, cat_map)
    cats = cats.merge(_parse_indices(grid, cat_map), on="category_code", how="left")
    flows = _parse_flows(grid, cat_map)
    unknown = set(flows["category_code"]) - set(cats["category_code"])
    if unknown:
        raise LayoutError(f"flows: categories absent from net assets table: {sorted(unknown)}")
    cats = cats.merge(flows, on="category_code", how="left")
    cats.insert(0, "as_of_date", as_of)

    assets = _parse_assets(grid)
    assets.insert(0, "as_of_date", as_of)
    return ParsedWeek(
        as_of_date=as_of,
        date_source=date_source,
        sheet_name=str(sheet["sheet_name"].iloc[0]),
        categories=cats.reindex(columns=CATEGORY_COLUMNS),
        assets=assets.reindex(columns=ASSET_COLUMNS),
    )