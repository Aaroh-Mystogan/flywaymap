# FlywayMap (Bird Migration Explorer)

One website with every bird we have data for:
- **GPS-tagged species** from all downloaded Movebank Data Repository and Zenodo studies, cleaned and mined with the
  FlywayMap package (`flywaymap/`): migration legs, timing, ST-DBSCAN stopover hotspots, DTW-clustered routes,
  unusual journeys, and a "birds near you" table from where tagged birds really were.
- **GBIF top-500 species**: monthly sightings per country, effort-corrected latitude curves and the
  resident / partial / strong migrant classification.
- **Birds near you**: GPS-tag table (works offline) plus a live GBIF query.

## Run
0. (Once, for sightings of ALL species) double-click **`GET_GBIF_CUBES.bat`**: it asks GBIF for two summary downloads
   (sightings per species x month x 1-degree cell, and all bird sightings per cell for effort correction). Needs a free
   GBIF.org account. Or run `python pipeline\gbif_cube.py --print-sql` and paste the two queries at
   https://www.gbif.org/occurrence/download/sql, then put both zip files in `top500_gbif\cube\`.
1. Double-click **`BUILD_AND_RUN.bat`**. It runs `pipeline\build_all.py`, then opens http://localhost:8765/index.html.
2. Next time, if the data has not changed, just double-click `site\start.bat`.

Needs Python 3.10+ with numpy, pandas, scipy, scikit-learn (`pip install numpy pandas scipy scikit-learn`).

## What the build does (`pipeline/build_all.py`)
| Stage | Output |
|---|---|
| 1 extract: read every location file (CSV, CSV.GZ, ZIP), drop hidden/outlier-flagged fixes and Argos classes 0/A/B/Z, thin to 1 fix per 3 h per bird | `clean/extracted/`, `clean/extract_index.csv` |
| 2 partition by species | `clean/by_species/` |
| 3 mine each species with FlywayMap (settings adapt to data quality: dense GPS, Argos/6-12 h, geolocator) | `site/data/sp/*.json`, `clean/gps_species_summary.csv`, `clean/gps_legs_all.csv`, `clean/gps_hotspots_all.csv` |
| 3b sightings: effort-corrected 1-degree monthly maps, flyway-region migration paths, arrival/departure months and migrant class for every species in the GBIF cubes (`pipeline/mine_gbif_cube.py`) | `site/data/gbif/*.json`, `clean/report/sightings_*.csv` |
| 4 combine with GBIF data | `site/data/index.json`, `gbif.json`, `nearme.json` |

After every build, **`clean/BUILD_REPORT.md`** summarises the run with every number for the project report
(tables in `clean/report/`, full logs in `clean/logs/`).

Stages skip finished work. Re-mine one species: `python pipeline\build_all.py --skip-extract --species "Ciconia ciconia"`.
Errors per species go to `clean/mine_errors.log` and `clean/mine_failures.json`; the build carries on.

## Older pieces
`pipeline/*.py` (clean_tracks, mine_tracks, mine_gbif, ...) are the earlier 4-species pipeline used in the midterm
report; `mine_gbif.py` still produces `clean/species_classification.csv` and `species_mined.json`, which the new build reads.
The previous page is kept in `site/legacy/`.

## Data licences
Most studies are CC0; some are CC-BY (credit required) or CC-BY-NC (non-commercial only). Each species page lists
its studies with licence and DOI. Raw data folders are not for publishing.
