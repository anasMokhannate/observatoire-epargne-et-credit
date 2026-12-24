"""AMMC weekly parser: every fact of PROJECT_BRIEF section 6.4, and the cases it must refuse."""

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pipeline.transform.bronze import read_workbook
from pipeline.transform.parsers import LayoutError
from pipeline.transform.parsers.ammc_weekly import date_from_name, parse, resolve_as_of_date

FIXTURES = Path(__file__).parent / "fixtures" / "ammc"
XLS = FIXTURES / "stat_opcvm_hebdo_ammc_27-11-2026.xls"
XLSX = FIXTURES / "stat_opcvm_hebdo_ammc_04-12-2026.xlsx"


def bronze(path: Path) -> tuple[pd.DataFrame, list[str]]:
    """Cells and text boxes of a fixture, as bronze stores them."""
    cells, texts = read_workbook(path.read_bytes())
    return cells, [text for _, text in texts]


@pytest.fixture(scope="module")
def week():
    cells, texts = bronze(XLS)
    return parse(cells, texts, "STAT_OPCVM_HEBDO_AMMC_27-11-2026.xls")


def by_code(frame: pd.DataFrame, column: str = "category_code") -> pd.DataFrame:
    return frame.set_index(column)


# ---------------------------------------------------------------- section 6.4


def test_as_of_date_comes_from_text_box(week):
    assert (week.as_of_date, week.date_source, week.sheet_name) == (date(2026, 11, 27), "textbox", "Français ")
    assert set(week.categories.as_of_date) == {date(2026, 11, 27)}


def test_published_values(week):
    cats = by_code(week.categories)
    assert cats.loc["total", "fund_count"] == 637
    assert cats.loc["total", "net_assets_mad"] == 815_559_864_306.6233
    assert cats.loc["actions", "net_assets_mad"] == pytest.approx(68_542_849_844.17, abs=0.01)
    assert cats.loc["omlt", "perf_index"] == pytest.approx(238.3006, abs=1e-4)
    assert cats.loc["total", "redemptions_mad"] == 24_396_322_637.79
    assets = by_code(week.assets, "line_code")
    assert assets.loc["actif_total", "amount_mad"] == pytest.approx(845_873_609_000.11, abs=0.01)
    assert len(week.assets) == 12


def test_all_categories_and_footnote_digits_removed(week):
    assert list(week.categories.category_code) == [
        "actions", "diversifie", "monetaire", "oct", "omlt", "contractuel", "total"
    ]
    cats = by_code(week.categories)
    assert pd.isna(cats.loc["contractuel", "perf_index"])  # no index for contractual funds
    assert cats.loc["actions", "perf_index"] == pytest.approx(903.5946, abs=1e-4)  # label was "Actions1"


def test_stray_unlabelled_value_in_flows_is_ignored(week):
    # column I holds 19,463,275,734.27 under no header; it must appear nowhere
    assert 19_463_275_734.27 not in set(week.categories.redemptions_mad)


@pytest.mark.parametrize("measure", ["fund_count", "net_assets_mad", "subscriptions_mad", "redemptions_mad"])
def test_categories_sum_to_total(week, measure):
    cats = by_code(week.categories)
    assert cats.drop("total")[measure].sum() == pytest.approx(cats.loc["total", measure], rel=1e-9)


def test_top_level_asset_lines_sum_to_actif_total(week):
    assets = by_code(week.assets, "line_code")
    top = assets[assets.parent_code.isna()].drop("actif_total")
    assert list(top.index) == ["valeurs_cotees_vc", "valeurs_non_cotees_vnc", "autres_elements_d_actif"]
    assert top.amount_mad.sum() == pytest.approx(assets.loc["actif_total", "amount_mad"], rel=1e-6)


def test_children_sum_to_their_parent(week):
    assets = week.assets
    for parent in ["valeurs_cotees_vc", "valeurs_non_cotees_vnc"]:
        children = assets[assets.parent_code == parent].amount_mad.sum()
        assert children == pytest.approx(assets[assets.line_code == parent].amount_mad.iloc[0], rel=1e-6)


@pytest.mark.parametrize("path", [XLS, XLSX], ids=["xls", "xlsx"])
def test_flows_are_weekly(path):
    """Δ net assets = net flows + market effect, with market effect ≈ previous assets × index return."""
    cells, texts = bronze(path)
    cats = parse(cells, texts, path.name).categories
    with_index = cats[cats.perf_index.notna()]
    assert len(with_index) == 5
    for row in with_index.itertuples():
        previous = row.net_assets_mad / (1 + row.chg_week_pct_pub / 100)
        market_effect = (row.net_assets_mad - previous) - (row.subscriptions_mad - row.redemptions_mad)
        implied_return = market_effect / previous * 100
        assert implied_return == pytest.approx(row.idx_chg_week_pct_pub, abs=0.05), row.category_code


def test_xlsx_file_of_the_next_week():
    cells, texts = bronze(XLSX)
    week = parse(cells, texts, XLSX.name)
    assert (week.as_of_date, week.date_source) == (date(2026, 12, 4), "textbox")
    assert len(week.categories) == 7 and len(week.assets) == 12


# ---------------------------------------------------------------- refusals


def test_date_mismatch_is_refused():
    cells, texts = bronze(XLS)
    with pytest.raises(LayoutError, match="mismatch"):
        parse(cells, texts, "STAT_OPCVM_HEBDO_AMMC_20-11-2026.xls")


def test_unknown_category_is_refused():
    cells, texts = bronze(XLS)
    cells.loc[cells.value_text == "Contractuel", "value_text"] = "Immobilier"
    with pytest.raises(LayoutError, match="unknown category label 'Immobilier'"):
        parse(cells, texts, XLS.name)


def test_missing_table_is_refused():
    cells, texts = bronze(XLS)
    cells = cells[cells.value_text != "Indices De Performance"]
    with pytest.raises(LayoutError, match="indices de performance"):
        parse(cells, texts, XLS.name)


def test_missing_header_is_refused():
    cells, texts = bronze(XLS)
    cells.loc[(cells.row == 21) & (cells.value_text == "Montant"), "value_text"] = "Encours"
    with pytest.raises(LayoutError, match="missing header"):
        parse(cells, texts, XLS.name)


def test_label_where_a_number_is_expected_is_refused():
    cells, texts = bronze(XLS)
    target = (cells.row == 22) & (cells.col == 3)
    cells.loc[target, ["value_text", "value_num"]] = ["voir note", float("nan")]
    with pytest.raises(LayoutError, match=r"cell \(22, 3\)"):
        parse(cells, texts, XLS.name)


def test_file_without_any_date_is_refused():
    cells, _ = bronze(XLS)
    with pytest.raises(LayoutError, match="no as-of date"):
        parse(cells, [], "statistiques.xls")


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("STAT_OPCVM_HEBDO_AMMC_02-01-2026", date(2026, 1, 2)),
        ("stat_opcvm_hebdo_ammc_02012026", date(2026, 1, 2)),
        ("STAT-OPCVM-HEBDO-AMMC_06-02-2026", date(2026, 2, 6)),
        ("STAT_OPCVM_HEBDO_AMMC 15.05.2020.xls", date(2020, 5, 15)),
        ("STAT_OPCVM_HEBDO03062016.xlsx", date(2016, 6, 3)),
        ("stat_opcvm_hebdo_ammc_29122023_1.xls", date(2023, 12, 29)),
        ("STAT_OPCVM_HEBDO_AMMC_31-02-2026", None),  # not a real date
        ("statistiques.xls", None),
        (None, None),
    ],
)
def test_date_from_name(name, expected):
    assert date_from_name(name) == expected


def test_date_from_name_is_the_fallback():
    assert resolve_as_of_date([], "STAT_OPCVM_HEBDO_AMMC_02-01-2026.xls") == (date(2026, 1, 2), "filename")
    title = "STATISTIQUES  OPCVM HEBDOMADAIRES  AU 29/12/2023 \n\n(version du 17/01/2024. Annule et remplace)"
    assert resolve_as_of_date([title], None) == (date(2023, 12, 29), "textbox")
