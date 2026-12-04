"""Movebank: read exported CSVs or call the direct-read REST service.

Docs: https://github.com/movebank/movebank-api-doc  (API)
      https://www.movebank.org/cms/movebank-content/access-data
You must accept each study's licence/terms. The API doc describes a handshake:
the first request returns an HTML page containing "License Terms:"; you take the
MD5 of that page and repeat the request with the session cookie and the md5sum.
``fetch_events`` does NOT do the cookie handshake and was never run against the
live service (no network in our build environment). Reading CSV files exported
from the website after accepting the terms there is the supported route.
"""
from __future__ import annotations

import io
import re

import pandas as pd

from . import _http
from .clean import standardize

BASE = "https://www.movebank.org/movebank/service/direct-read"

COLUMN_MAP = {
    "individual-local-identifier": "bird_id",
    "tag-local-identifier": "tag_id",
    "location-lat": "lat",
    "location-long": "lon",
    "individual-taxon-canonical-name": "species",
    "visible": "visible",
    "timestamp": "timestamp",
}


def from_dataframe(df: pd.DataFrame, species: str | None = None) -> pd.DataFrame:
    """Map Movebank column names to the FlywayMap schema."""
    d = df.rename(columns=COLUMN_MAP)
    if "bird_id" not in d.columns and "tag_id" in d.columns:
        d["bird_id"] = d["tag_id"]
    if species and "species" not in d.columns:
        d["species"] = species
    keep = [c for c in ("bird_id", "species", "timestamp", "lat", "lon", "visible") if c in d.columns]
    return standardize(d[keep])


def read_csv(path: str, species: str | None = None) -> pd.DataFrame:
    return from_dataframe(pd.read_csv(path, low_memory=False), species)


def fetch_events(study_id: int, user: str, password: str, individuals: list[str] | None = None,
                 start: str | None = None, end: str | None = None, license_md5: str | None = None,
                 http=_http.fetch) -> pd.DataFrame:
    """Download GPS events of one study. ``start``/``end`` are 'YYYYMMDDHHMMSSmmm' strings."""
    params = {"entity_type": "event", "study_id": study_id, "attributes": "all", "sensor_type_id": 653}  # 653 = GPS
    if individuals:
        params["individual_local_identifiers"] = ",".join(individuals)
    if start:
        params["timestamp_start"] = start
    if end:
        params["timestamp_end"] = end
    if license_md5:
        params["license-md5"] = license_md5
    raw = http(BASE, params=params, auth=(user, password)).decode("utf-8", errors="replace")
    if raw.lstrip().lower().startswith("<html"):
        m = re.search(r"[0-9a-f]{32}", raw)
        hint = f" A hash was found in the page ({m.group(0)}); accept the terms on the website or follow the handshake in the API docs." if m else ""
        raise PermissionError("Movebank returned a licence page instead of data." + hint)
    return from_dataframe(pd.read_csv(io.StringIO(raw), low_memory=False))
