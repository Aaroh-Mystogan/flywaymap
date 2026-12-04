"""Score pipeline output against the planted truth of the synthetic dataset."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import adjusted_rand_score

from . import nearme
from .geo import haversine_km
from .stopovers import day_sets, jaccard


def stopover_recovery(truth_stops: pd.DataFrame, hotspots: pd.DataFrame, tol_km: float = 30.0) -> dict:
    """Fraction of planted stopover sites with a detected hotspot of the same species within tol_km."""
    found, dists = 0, []
    for t in truth_stops.itertuples():
        if t.site in ("breeding", "wintering"):
            continue
        h = hotspots[hotspots["species"] == t.species]
        if h.empty:
            dists.append(np.inf)
            continue
        d = haversine_km(t.lat, t.lon, h["lat"].to_numpy(), h["lon"].to_numpy()).min()
        dists.append(float(d))
        found += d <= tol_km
    n = len(dists)
    # precision: share of detected hotspots that sit on a planted site
    planted = truth_stops[~truth_stops["site"].isin(["breeding", "wintering"])]
    good = 0
    for h in hotspots.itertuples():
        q = planted[planted["species"] == h.species]
        good += bool(len(q)) and haversine_km(h.lat, h.lon, q["lat"].to_numpy(), q["lon"].to_numpy()).min() <= tol_km
    return {"n_planted": n, "n_found": int(found), "recall": found / max(n, 1), "median_km": float(np.median(dists)) if dists else None,
            "n_hotspots": int(len(hotspots)), "precision": good / max(len(hotspots), 1)}


def departure_error(truth_dep: pd.DataFrame, legs: pd.DataFrame) -> dict:
    """Days between detected leg start and planted departure, matched by bird and season and year."""
    t = truth_dep.copy()
    t["year"] = t["dep_date"].dt.year
    m = legs.merge(t, on=["bird_id", "season"], suffixes=("", "_t"))
    m = m[(m["start_date"] - m["dep_date"]).dt.days.abs() < 40]
    err = (m["start_date"] - m["dep_date"]).dt.days.abs()
    return {"n_matched": int(len(m)), "n_truth": int(len(t)), "median_abs_days": float(err.median()),
            "within_3_days": float((err <= 3).mean())}


def detour_flagged(truth_detour: dict, deviation: pd.DataFrame) -> dict:
    d = deviation[(deviation["bird_id"] == truth_detour["bird_id"]) & (deviation["season"] == truth_detour["season"])
                  & (deviation["start_date"].dt.year == truth_detour["year"])]
    others = deviation.drop(d.index)
    return {"detour_flagged": bool(d["flag_route_deviation"].any()), "false_positives": int(others["flag_route_deviation"].sum()),
            "n_legs": int(len(deviation))}


def evaluate(r: dict, truth: dict) -> dict:
    out = {
        "stopovers": stopover_recovery(truth["stopovers"], r["hotspots"]),
        "departures": departure_error(truth["departures"], r["legs"]),
        "detour": detour_flagged(truth["detour"], r["deviation"]),
        "route_quality": r["route_quality"],
        "nearme": nearme.precision_at_k(r["daily"], r["params"], k=3, max_queries=300),
    }
    if "weather" in r:
        out["weather"] = r["weather"]["model"]
    return out
