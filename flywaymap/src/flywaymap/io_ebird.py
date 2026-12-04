"""eBird API 2.0 client for recent observations. Needs a free key:
https://ebird.org/api/keygen   Docs: https://documenter.getpostman.com/view/664302/S1ENwy59
Only the 'recent observations' endpoints (last 30 days) are used here. Full history
needs the EBD download (https://ebird.org/science/use-ebird-data), which has its own terms."""
from __future__ import annotations

import pandas as pd

from . import _http

BASE = "https://api.ebird.org/v2"


def _to_df(rows: list[dict]) -> pd.DataFrame:
    cols = ["species", "common", "lat", "lon", "date", "checklist_id", "count"]
    if not rows:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame({
        "species": [r.get("speciesCode") for r in rows], "common": [r.get("comName") for r in rows],
        "lat": [r.get("lat") for r in rows], "lon": [r.get("lng") for r in rows],
        "date": pd.to_datetime([r.get("obsDt") for r in rows]),
        "checklist_id": [r.get("subId") for r in rows], "count": [r.get("howMany") for r in rows],
    })


def recent_by_region(region: str, api_key: str, back: int = 30, http=_http.fetch_json) -> pd.DataFrame:
    """Recent observations in a region code such as 'US-NY' (max 30 days back)."""
    return _to_df(http(f"{BASE}/data/obs/{region}/recent", params={"back": back}, headers={"X-eBirdApiToken": api_key}))


def recent_nearby(lat: float, lon: float, api_key: str, dist_km: int = 25, back: int = 14, http=_http.fetch_json) -> pd.DataFrame:
    return _to_df(http(f"{BASE}/data/obs/geo/recent", params={"lat": lat, "lng": lon, "dist": dist_km, "back": back},
                       headers={"X-eBirdApiToken": api_key}))
