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
| 244 non-empty cells instead of 197-200 | 2016, 2017 | Older layout holds more; to inspect in milestone 4 |
| Each year may contain a zip archive of the whole year (`2016.zip` 4.3 MB, `2020.zip` 2.6 MB) | 2016, 2020 seen | 2020 has only 43 weekly files: the zip may hold missing weeks. Bronze refuses zips for now; decide in milestone 5 |

## Bank Al-Maghrib

All 16 configured datasets hold two `.xlsx` files (historical and latest). Layouts not inspected yet (milestone 8).

No configured dataset publishes CSV.
