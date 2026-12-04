"""Weather: wind support for a travelling bird, daily weather annotation, and a
model of whether weather explains departure days.

ERA5 gives 10 m wind as east (u10) and north (v10) components in m/s, the
direction the wind blows TOWARDS.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import f1_score, roc_auc_score
from sklearn.model_selection import GroupKFold


def tail_cross(u, v, heading_deg):
    """Return ``(tailwind, crosswind)`` in m/s for a bird heading ``heading_deg``
    (degrees clockwise from north). Tailwind > 0 helps; crosswind > 0 pushes the
    bird to its right."""
    h = np.radians(np.asarray(heading_deg, dtype=float))
    u, v = np.asarray(u, dtype=float), np.asarray(v, dtype=float)
    tail = u * np.sin(h) + v * np.cos(h)
    cross = u * np.cos(h) - v * np.sin(h)
    return tail, cross


def annotate_daily(daily: pd.DataFrame, weather: pd.DataFrame, max_km: float = 150.0) -> pd.DataFrame:
    """Attach the weather of the nearest weather point on the same date.

    ``weather`` needs: date, lat, lon, u10, v10 (optional: tp, daily means).
    Works with any grid (ERA5 is 0.25 degrees). Rows farther than ``max_km`` from
    every weather point get NaN.
    """
    from scipy.spatial import cKDTree

    w = weather.copy()
    w["date"] = pd.to_datetime(w["date"]).dt.normalize()
    cols = [c for c in ("u10", "v10", "tp") if c in w.columns]
    d = daily.copy()
    for c in cols:
        d[c] = np.nan
    wd = {k: g for k, g in w.groupby("date")}
    for date, idx in d.groupby("date").groups.items():
        g = wd.get(date)
        if g is None:
            continue
        lat0 = float(g["lat"].mean())
        scale = np.cos(np.radians(lat0))
        tree = cKDTree(np.column_stack([g["lat"] * 111.19, g["lon"] * 111.19 * scale]))
        pts = d.loc[idx]
        dist, nn = tree.query(np.column_stack([pts["lat"] * 111.19, pts["lon"] * 111.19 * scale]))
        ok = dist <= max_km
        for c in cols:
            vals = g[c].to_numpy()[nn]
            d.loc[idx, c] = np.where(ok, vals, np.nan)
    return d


def departure_dataset(legs: pd.DataFrame, daily_weather: pd.DataFrame, window_days: int = 14) -> pd.DataFrame:
    """Rows = the ``window_days`` days up to and including each leg's start date for
    that bird; label ``depart`` = 1 on the start date. Features: tailwind and
    crosswind along the leg's bearing, wind speed, precipitation if present."""
    rows = []
    for _, leg in legs.iterrows():
        g = daily_weather[(daily_weather["bird_id"] == leg["bird_id"]) & (daily_weather["date"] <= leg["start_date"]) &
                          (daily_weather["date"] > leg["start_date"] - pd.Timedelta(days=window_days))]
        if g.empty or g["u10"].isna().all():
            continue
        tail, cross = tail_cross(g["u10"], g["v10"], leg["bearing"])
        feat = pd.DataFrame({
            "bird_id": g["bird_id"].to_numpy(), "leg_id": leg["leg_id"], "date": g["date"].to_numpy(),
            "tailwind": np.asarray(tail), "crosswind": np.abs(np.asarray(cross)),
            "wind_speed": np.hypot(g["u10"], g["v10"]).to_numpy(),
            "precip": g["tp"].to_numpy() if "tp" in g else 0.0,
            "depart": (g["date"] == leg["start_date"]).astype(int).to_numpy(),
        })
        rows.append(feat)
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


FEATURES = ["tailwind", "crosswind", "wind_speed", "precip"]


def departure_model(ds: pd.DataFrame, seed: int = 42, n_splits: int = 5) -> dict:
    """Random forest predicting departure days; cross-validated by bird so the
    model is never tested on a bird it saw. Returns AUC, F1 and feature importances.

    Interpret with care: this shows WHICH weather variables are associated with
    departure timing, not that they cause it."""
    if ds.empty or ds["depart"].sum() < 5:
        return {"error": "not enough departures"}
    x, y, groups = ds[FEATURES].fillna(0.0).to_numpy(), ds["depart"].to_numpy(), ds["bird_id"].to_numpy()
    n_splits = min(n_splits, len(set(groups)))
    proba = np.zeros(len(ds))
    for tr, te in GroupKFold(n_splits=n_splits).split(x, y, groups):
        rf = RandomForestClassifier(n_estimators=200, class_weight="balanced", min_samples_leaf=3, random_state=seed, n_jobs=1)
        rf.fit(x[tr], y[tr])
        proba[te] = rf.predict_proba(x[te])[:, 1]
    rf = RandomForestClassifier(n_estimators=200, class_weight="balanced", min_samples_leaf=3, random_state=seed, n_jobs=1).fit(x, y)
    return {
        "auc": float(roc_auc_score(y, proba)), "f1": float(f1_score(y, proba >= 0.5)),
        "n_rows": int(len(ds)), "n_departures": int(y.sum()),
        "importance": {f: round(float(v), 4) for f, v in sorted(zip(FEATURES, rf.feature_importances_), key=lambda kv: -kv[1])},
    }


def era5_request(year, months, days, area, hours=("00:00", "06:00", "12:00", "18:00")) -> tuple[str, dict]:
    """Build the ``(dataset, request)`` pair for ``cdsapi.Client().retrieve``.

    ``area`` = [north, west, south, east] in degrees. Check the variable and field
    names against the CDS web form's "Show API request" button before large jobs.
    """
    request = {
        "product_type": ["reanalysis"],
        "variable": ["10m_u_component_of_wind", "10m_v_component_of_wind", "total_precipitation"],
        "year": [str(year)],
        "month": [f"{m:02d}" for m in months],
        "day": [f"{d:02d}" for d in days],
        "time": list(hours),
        "area": list(area),
        "data_format": "netcdf",
    }
    return "reanalysis-era5-single-levels", request
