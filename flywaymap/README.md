# FlywayMap

Mine GPS bird-tracking data for **migration routes, stopover sites and timing**, show them on a map, and answer **"which migratory birds might I see around me?"**

Student data-mining project. The core needs only `numpy`, `pandas`, `scipy` and `scikit-learn`; the web app is static HTML/JS (Leaflet from a CDN), with no server.

> **Status.** This folder is the reusable mining package. It was developed and unit-tested on a *synthetic* set with planted ground truth, then run on real Movebank / Dryad / Zenodo tracks and GBIF counts by `../pipeline/build_all.py` (see `../README.md`).

## Quick start
```bash
pip install -e ".[dev]"
python -m flywaymap demo          # builds synthetic data, runs everything, writes web/data/flyway.json
cd web && python -m http.server 8000   # open http://localhost:8000
python -m pytest -q
```

## With real data
Download a Movebank study's events as CSV (after accepting its terms), then
`python -m flywaymap run data/raw/study.csv --species "Ciconia ciconia"`.

## What is inside
cleaning · migration legs · ST-DBSCAN stopovers + hotspots · DTW / Fréchet route clustering · PELT timing · behavior states · near-me scoring (GPS + sightings) · co-occurrence rules · PrefixSpan · route-deviation outliers · ERA5 tailwind model · static web map.


## Known limits
No antimeridian support · TRACLUS not implemented · near-me score is a share of tracked birds, not a sighting probability · real map tiles untested.

## Licence
MIT. Data you download keep their own licences; never commit raw GPS data.
