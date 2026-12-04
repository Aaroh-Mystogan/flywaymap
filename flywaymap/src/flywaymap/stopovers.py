"""Stopover detection: ST-DBSCAN per bird, then DBSCAN across birds for hotspots."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.cluster import DBSCAN
from sklearn.neighbors import NearestNeighbors

from .config import Params
from .geo import EARTH_RADIUS_KM, to_xy_km

STOP_COLUMNS = ["bird_id", "species", "cluster", "start", "end", "hours", "n_fixes", "lat", "lon", "kind"]


def st_dbscan_labels(xy_km: np.ndarray, t_hours: np.ndarray, eps_km: float, eps_hours: float, min_points: int) -> np.ndarray:
    """ST-DBSCAN (Birant & Kut 2007): two points are neighbours if they are within
    ``eps_km`` in space AND ``eps_hours`` in time. Returns cluster labels (-1 = noise)."""
    n = len(xy_km)
    if n == 0:
        return np.array([], dtype=int)
    graph = NearestNeighbors(radius=eps_km).fit(xy_km).radius_neighbors_graph(xy_km, mode="distance").tocoo()
    keep = np.abs(t_hours[graph.row] - t_hours[graph.col]) <= eps_hours
    data = graph.data[keep] + 1e-9  # explicit zeros would be dropped as non-neighbours
    g = sparse.csr_matrix((data, (graph.row[keep], graph.col[keep])), shape=(n, n))
    return DBSCAN(eps=eps_km + 1e-6, min_samples=min_points, metric="precomputed").fit(g).labels_


def st_dbscan_stopovers(fixes: pd.DataFrame, p: Params | None = None) -> pd.DataFrame:
    """Space-time clusters per bird, classified as ``stopover``, ``residence``
    (longer than ``stop_max_days``) or ``edge`` (touching the start or end of the
    track, so their true length is unknown). Clusters shorter than
    ``stop_min_hours`` are dropped."""
    p = p or Params()
    rows = []
    for bird, g in fixes.groupby("bird_id", sort=False):
        g = g.sort_values("timestamp")
        x, y = to_xy_km(g["lat"], g["lon"])
        t0 = g["timestamp"].iloc[0]
        t_h = (g["timestamp"] - t0).dt.total_seconds().to_numpy() / 3600.0
        labels = st_dbscan_labels(np.column_stack([x, y]), t_h, p.stop_eps_km, p.stop_eps_hours, p.stop_min_points)
        first, last = g["timestamp"].iloc[0], g["timestamp"].iloc[-1]
        for c in sorted(set(labels) - {-1}):
            m = labels == c
            gc = g[m]
            start, end = gc["timestamp"].min(), gc["timestamp"].max()
            hours = (end - start).total_seconds() / 3600.0
            if hours < p.stop_min_hours:
                continue
            if (start - first).total_seconds() < 86400 or (last - end).total_seconds() < 86400:
                kind = "edge"
            elif hours >= p.stop_max_days * 24:
                kind = "residence"
            else:
                kind = "stopover"
            rows.append({
                "bird_id": bird, "species": gc["species"].iloc[0], "cluster": int(c), "start": start, "end": end,
                "hours": hours, "n_fixes": int(m.sum()), "lat": float(gc["lat"].mean()), "lon": float(gc["lon"].mean()), "kind": kind,
            })
    return pd.DataFrame(rows, columns=STOP_COLUMNS)


def hotspots(stops: pd.DataFrame, species_code: str, p: Params | None = None):
    """Cluster stopovers of different birds into shared hotspots.

    Returns ``(stops_with_hotspot, hotspot_table)``. Hotspot table columns:
    hotspot_id, lat, lon, n_birds, n_visits, median_days, months (arrival months).
    """
    p = p or Params()
    s = stops[stops["kind"] == "stopover"].copy().reset_index(drop=True)
    if s.empty:
        s["hotspot_id"] = pd.Series(dtype=object)
        return s, pd.DataFrame(columns=["hotspot_id", "lat", "lon", "n_birds", "n_visits", "median_days", "months"])
    coords = np.radians(s[["lat", "lon"]].to_numpy())
    labels = DBSCAN(eps=p.hotspot_eps_km / EARTH_RADIUS_KM, min_samples=2, metric="haversine").fit(coords).labels_
    s["label"] = labels
    rows, ids = [], {}
    for lab in sorted(set(labels) - {-1}):
        g = s[s["label"] == lab]
        if g["bird_id"].nunique() < p.hotspot_min_birds:
            continue
        if g["hours"].median() / 24.0 < p.hotspot_min_median_days:
            continue
        ids[lab] = f"{species_code}-H{len(ids) + 1}"
        rows.append({
            "hotspot_id": ids[lab], "lat": float(g["lat"].median()), "lon": float(g["lon"].median()),
            "n_birds": int(g["bird_id"].nunique()), "n_visits": int(len(g)),
            "median_days": float(g["hours"].median() / 24.0),
            "months": sorted(int(m) for m in g["start"].dt.month.unique()),
        })
    s["hotspot_id"] = s["label"].map(ids)
    return s.drop(columns="label"), pd.DataFrame(rows)


def day_sets(df: pd.DataFrame, start_col: str, end_col: str) -> set:
    """Set of (bird, date) pairs covered by intervals, used to compare methods."""
    out = set()
    for _, r in df.iterrows():
        for d in pd.date_range(pd.Timestamp(r[start_col]).normalize(), pd.Timestamp(r[end_col]).normalize(), freq="D"):
            out.add((r["bird_id"], d))
    return out


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)
