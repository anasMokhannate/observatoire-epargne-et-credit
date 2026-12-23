"""Text and number normalisation."""

import math

import pytest

from pipeline.transform.normalize import label_key, norm, parse_number, slug


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("  Diversifiés\u00a0 ", "diversifies"),
        ("STATISTIQUES  OPCVM HEBDOMADAIRES AU  27/11/2026", "statistiques opcvm hebdomadaires au 27/11/2026"),
        ("Actif\nTotal Par Catégorie", "actif total par categorie"),
        ("Monétaire", "monetaire"),
        (None, ""),
        (math.nan, ""),
        (637, "637"),
    ],
)
def test_norm(text, expected):
    assert norm(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Actions1", "actions"), ("Obligations CT2", "obligations ct"), ("Diversifiés 1", "diversifies"),
     ("Total", "total"), (None, "")],
)
def test_label_key(text, expected):
    assert label_key(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Valeurs cotées (VC)", "valeurs_cotees_vc"), ("Actif total", "actif_total"),
     ("VNC Obligations émises ou garanties par l'Etat", "vnc_obligations_emises_ou_garanties_par_l_etat")],
)
def test_slug(text, expected):
    assert slug(text) == expected


@pytest.mark.parametrize(
    ("text", "num", "expected"),
    [
        ("815 559 864 306,62", 815559864306.6233, 815559864306.6233),  # the stored number wins
        ("1 234,56", None, 1234.56),
        ("1\u202f234,56", None, 1234.56),
        ("1.234,5", None, 1234.5),
        ("1,234.5", None, 1234.5),
        ("1.234.567", None, 1234567.0),
        ("-2,15 %", None, -2.15),
        ("238.3006", None, 238.3006),
        ("637", None, 637.0),
        ("-", None, None),
        ("n.d.", None, None),
        ("  ", None, None),
        (None, None, None),
        (None, math.nan, None),
        (math.nan, math.nan, None),
    ],
)
def test_parse_number(text, num, expected):
    assert parse_number(text, num) == expected


@pytest.mark.parametrize("text", ["Total", "12-3", "1,2,3"])
def test_parse_number_refuses_text(text):
    with pytest.raises(ValueError, match="not a number"):
        parse_number(text)
