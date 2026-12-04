"""GBIF occurrence search (no key needed for search). Docs: https://techdocs.gbif.org/en/openapi/
Search is capped at offset+limit <= 100,000; use the download API
(https://techdocs.gbif.org/en/data-use/api-downloads) for more and cite the download DOI."""
from __future__ import annotations

import pandas as pd

from . import _http

BASE = "https://api.gbif.org/v1"


def match_species(name: str, http=_http.fetch_json) -> int | None:
    """Scientific name -> GBIF taxonKey."""
    r = http(f"{BASE}/species/match", params={"name": name})
    return r.get("usageKey")


def occurrences(taxon_key: int, year: str | int | None = None, country: str | None = None, max_records: int = 3000,
                http=_http.fetch_json) -> pd.DataFrame:
    """Georeferenced human observations for a taxon, paged 300 at a time."""
    rows, offset = [], 0
    while offset < max_records:
        params = {"taxonKey": taxon_key, "hasCoordinate": "true", "basisOfRecord": "HUMAN_OBSERVATION", "limit": 300, "offset": offset}
        if year:
            params["year"] = year
        if country:
            params["country"] = country
        page = http(f"{BASE}/occurrence/search", params=params)
        rows += page.get("results", [])
        if page.get("endOfRecords", True):
            break
        offset += 300
    df = pd.DataFrame({
        "species": [r.get("species") for r in rows], "lat": [r.get("decimalLatitude") for r in rows],
        "lon": [r.get("decimalLongitude") for r in rows], "date": pd.to_datetime([r.get("eventDate") for r in rows], errors="coerce", utc=True).tz_convert(None),
    })
    return df.dropna(subset=["lat", "lon", "date"]).reset_index(drop=True)
