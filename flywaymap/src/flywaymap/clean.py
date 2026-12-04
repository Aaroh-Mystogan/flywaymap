"""Standardise and clean raw GPS fixes."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import Params
from .geo import haversine_km

REQUIRED = ["bird_id", "timestamp", "lat", "lon"]


def standardize(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy with the standard schema.

    Required columns: bird_id, timestamp, lat, lon. Optional: species, visible.
    Timestamps are converted to naive UTC.
    """
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required column(s): {missing}. Found: {list(df.columns)}")
    out = df.copy()
    out["bird_id"] = out["bird_id"].astype(str)
    out["timestamp"] = pd.to_datetime(out["timestamp"], utc=True, errors="coerce").dt.tz_convert(None)
    out["lat"] = pd.to_numeric(out["lat"], errors="coerce")
    out["lon"] = pd.to_numeric(out["lon"], errors="coerce")
    if "species" not in out.columns:
        out["species"] = "unknown"
    out["species"] = out["species"].fillna("unknown").astype(str)
    if "visible" not in out.columns:
        out["visible"] = True
    out["visible"] = out["visible"].map(
        lambda v: True if pd.isna(v) else (v if isinstance(v, (bool, np.bool_)) else str(v).strip().lower() in ("true", "1", "t", "yes"))
    )
    return out.sort_values(["bird_id", "timestamp"], kind="mergesort").reset_index(drop=True)


def _remove_spikes(lat, lon, t_hours, max_speed_kmh: float, max_passes: int = 5) -> np.ndarray:
    """Boolean keep-mask: drops fixes that are far from BOTH neighbours (speed spikes)."""
    keep = np.ones(len(lat), dtype=bool)
    for _ in range(max_passes):
        idx = np.flatnonzero(keep)
        if len(idx) < 3:
            break
        la, lo, th = lat[idx], lon[idx], t_hours[idx]
        dt = np.maximum(np.diff(th), 1e-6)
        speed = haversine_km(la[:-1], lo[:-1], la[1:], lo[1:]) / dt
        fast = speed > max_speed_kmh
        bad = np.zeros(len(idx), dtype=bool)
        bad[1:-1] = fast[:-1] & fast[1:]
        bad[0] = fast[0] and not fast[1]
        bad[-1] = fast[-1] and not fast[-2]
        if not bad.any():
            break
        keep[idx[bad]] = False
    return keep


def clean_tracks(df: pd.DataFrame, p: Params | None = None) -> tuple[pd.DataFrame, dict]:
    """Clean standardised fixes. Returns ``(clean_df, report)``.

    Steps: drop invisible (owner-flagged) fixes, invalid coordinates, duplicate
    timestamps, speed spikes; then add ``segment_id`` (tracks split at gaps).
    The report counts what each step removed.
    """
    p = p or Params()
    df = standardize(df)
    report: dict = {"n_input": int(len(df))}

    m = df["visible"].astype(bool)
    report["removed_flagged_invisible"] = int((~m).sum())
    df = df[m]

    ok = (
        df["lat"].between(-90, 90)
        & df["lon"].between(-180, 180)
        & df["timestamp"].notna()
        & ~((df["lat"] == 0) & (df["lon"] == 0))
    )
    report["removed_invalid_coordinates"] = int((~ok).sum())
    df = df[ok]

    n = len(df)
    df = df.drop_duplicates(["bird_id", "timestamp"], keep="first")
    report["removed_duplicates"] = int(n - len(df))

    keep_parts = []
    spikes = 0
    for _, g in df.groupby("bird_id", sort=False):
        t_h = (g["timestamp"] - g["timestamp"].iloc[0]).dt.total_seconds().to_numpy() / 3600.0
        k = _remove_spikes(g["lat"].to_numpy(), g["lon"].to_numpy(), t_h, p.max_speed_kmh)
        spikes += int((~k).sum())
        keep_parts.append(g[k])
    df = pd.concat(keep_parts) if keep_parts else df.iloc[0:0]
    report["removed_speed_spikes"] = spikes

    df = df.sort_values(["bird_id", "timestamp"], kind="mergesort").reset_index(drop=True)
    dt_h = df.groupby("bird_id")["timestamp"].diff().dt.total_seconds() / 3600.0
    new_seg = (dt_h > p.gap_hours) | dt_h.isna()
    seg_no = new_seg.groupby(df["bird_id"]).cumsum().astype(int)
    df["segment_id"] = df["bird_id"] + "#" + seg_no.astype(str)
    report["n_segments"] = int(df["segment_id"].nunique())
    report["n_output"] = int(len(df))
    report["n_birds"] = int(df["bird_id"].nunique())
    report["fraction_removed"] = round(1 - report["n_output"] / max(report["n_input"], 1), 5)
    return df, report


def thin_to_interval(df: pd.DataFrame, hours: float) -> pd.DataFrame:
    """Keep the first fix in every ``hours``-long time bin of each bird."""
    if hours <= 0 or df.empty:
        return df
    # unit-independent: pandas may store datetimes as ns, us or s
    bins = ((df["timestamp"] - pd.Timestamp("1970-01-01")).dt.total_seconds() // (hours * 3600.0)).to_numpy()
    out = df.assign(_bin=bins).drop_duplicates(["bird_id", "_bin"], keep="first").drop(columns="_bin")
    return out.reset_index(drop=True)
