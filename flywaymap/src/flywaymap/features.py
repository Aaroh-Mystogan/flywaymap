"""Per-fix movement features and the daily table used by most methods."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import Params
from .geo import bearing_deg, haversine_km


def add_step_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add dt_h, step_km, speed_kmh, bearing, turn_deg (0-180) within each segment."""
    df = df.sort_values(["bird_id", "timestamp"], kind="mergesort").reset_index(drop=True).copy()
    g = df.groupby("segment_id", sort=False)
    plat, plon, pt = g["lat"].shift(), g["lon"].shift(), g["timestamp"].shift()
    df["dt_h"] = (df["timestamp"] - pt).dt.total_seconds() / 3600.0
    df["step_km"] = haversine_km(plat, plon, df["lat"], df["lon"])
    df["speed_kmh"] = df["step_km"] / df["dt_h"]
    df["bearing"] = bearing_deg(plat, plon, df["lat"], df["lon"])
    diff = (df.groupby("segment_id", sort=False)["bearing"].diff().abs()) % 360.0
    df["turn_deg"] = np.where(diff > 180.0, 360.0 - diff, diff)
    # zero-length steps have no direction
    df.loc[df["step_km"] < 1e-6, ["bearing", "turn_deg"]] = np.nan
    return df


def daily_table(df: pd.DataFrame, p: Params | None = None) -> pd.DataFrame:
    """One row per bird and calendar day.

    Columns: bird_id, species, date, n_fixes, lat, lon (daily centroid) and
    shift_km (distance between this day's centroid and the previous day's,
    divided by the number of days in between; NaN if the gap is over 3 days).
    """
    p = p or Params()
    d = df.assign(date=df["timestamp"].dt.normalize())
    daily = (
        d.groupby(["bird_id", "date"], sort=True)
        .agg(species=("species", "first"), n_fixes=("lat", "size"), lat=("lat", "mean"), lon=("lon", "mean"))
        .reset_index()
    )
    daily = daily[daily["n_fixes"] >= p.min_fixes_per_day].reset_index(drop=True)
    g = daily.groupby("bird_id", sort=False)
    gap_days = g["date"].diff().dt.days
    dist = haversine_km(g["lat"].shift(), g["lon"].shift(), daily["lat"], daily["lon"])
    shift = dist / gap_days
    shift[gap_days > 3] = np.nan
    daily["gap_days"] = gap_days
    daily["shift_km"] = shift
    return daily
