# Source findings

What the real files showed, as opposed to what was expected. Updated as files are inspected.

## AMMC weekly files

Inspected: one file per year 2016-2026, plus the files of 27/11 and 04/12/2026 (13 files, 2026-12-23).

| Finding | Files | Consequence |
|---|---|---|
| Always one sheet, `"Français "` (trailing space), with 9 merged areas | all 13 | As in the brief |
| The as-of date is always in a text box, in `.xls` (TXO record) and in `.xlsx` (drawing) | all 13 | Bronze reads both; the brief's regex applies |
| The `.xlsx` text box is split in two pieces: `STATISTIQUES OPCVM HEBDOMADAIRES` and `  AU 03/06/2016` | all 7 `.xlsx` | Pieces joined as is, paragraphs separated by a line break |
| The number of spaces in the title varies (`HEBDOMADAIRES AU  27/11`, `HEBDOMADAIRES  AU 04/12`) | several | Normalise spaces before matching |
| Corrected versions exist: the 29/12/2023 file says *version du 17/01/2024. Annule et remplace la version précédente* | 2023 | Two files may describe the same week: milestone 4 must keep the latest |
| Column A has content | 2024 (29/11/2024) | Tables may start in column A: locate by text, never by position |
| 244 non-empty cells instead of 197-200: an extra table, *Nombre total de porteurs de parts* (unit holders by investor type: residents, non-residents, individuals, companies) | 2016, 2017 | Not in scope; the parser ignores it. Could feed a later analysis |
| Each year may contain a zip archive of the whole year (`2016.zip` 4.3 MB, `2020.zip` 2.6 MB) | 2016, 2020 seen | 2020 has only 43 weekly files: the zip may hold missing weeks. Bronze refuses zips for now; decide in milestone 5 |

### Parser results on one file per year (milestone 4)

All 13 files parse with the 2026 parser: no file quarantined, so no parser for an older layout was needed.
For every week, the six categories sum exactly to the published total (net assets, fund count, flows),
and the asset composition has the same 12 lines.

The weekly identity (implied return = index return within 0.05 points) holds for 12 of the 13 weeks. Exceptions:

| Week | Category | Implied return | Index return | Gap |
|---|---|---|---|---|
| 2025-12-26 | Actions | -3.754 % | -3.416 % | 0.34 pts |
| 2024-11-29 | Diversifiés | -0.329 % | -0.258 % | 0.07 pts |

Both are equity-exposed funds in weeks of large moves; all other categories of those files are within 0.01
points. The flows are therefore weekly as stated, but the 0.05 tolerance is too tight for equity funds: it stays
a `warn` check (milestone 7), with the threshold in `config/dq.yml`.

## Bank Al-Maghrib

All 16 configured datasets hold two `.xlsx` files (historical and latest). Layouts not inspected yet (milestone 8).

No configured dataset publishes CSV.
