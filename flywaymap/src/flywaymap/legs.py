"""Detect migration legs and residence-time stopovers from the daily table.

A *travel day* is a day whose centroid moved at least ``move_km_per_day`` from
the previous day. Travel days separated by at most ``max_pause_days`` are merged
into one *leg*; the days in between are *pauses*. A leg is kept as migration if
its net displacement is at least ``min_leg_km``. Pauses are the residence-time
stopovers, used as a simple baseline for ST-DBSCAN.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import Params
from .geo import bearing_deg, haversine_km

LEG_COLUMNS = [
    "leg_id", "bird_id", "species", "start_date", "end_date", "n_days", "travel_days",
    "pause_days", "start_lat", "start_lon", "end_lat", "end_lon", "distance_km",
    "net_km", "bearing", "direction", "season", "year",
]
PAUSE_COLUMNS = ["bird_id", "species", "leg_id", "start_date", "end_date", "days", "lat", "lon"]


def detect_legs(daily: pd.DataFrame, p: Params | None = None):
    """Return ``(legs, pauses, daily_with_phase)``.

    ``daily_with_phase`` gets a ``phase`` column: ``migration`` (travel day in a
    leg), ``stopover`` (pause day inside a leg) or ``resident``.
    """
    p = p or Params()
    legs, pauses = [], []
    phase = pd.Series("resident", index=daily.index, dtype=object)

    for bird, g in daily.groupby("bird_id", sort=False):
        g = g.reset_index()  # keeps the original index in column "index"
        moving = (g["shift_km"] >= p.move_km_per_day).to_numpy()
        pos = np.flatnonzero(moving)
        if len(pos) == 0:
            continue
        dates = g["date"].to_numpy()
        runs, start, prev = [], pos[0], pos[0]
        for k in pos[1:]:
            gap = (dates[k] - dates[prev]) / np.timedelta64(1, "D")
            if gap > p.max_pause_days + 1:
                runs.append((start, prev))
                start = k
            prev = k
        runs.append((start, prev))

        for i0, i1 in runs:
            s_idx = max(i0 - 1, 0)
            s_lat, s_lon = g.at[s_idx, "lat"], g.at[s_idx, "lon"]
            e_lat, e_lon = g.at[i1, "lat"], g.at[i1, "lon"]
            net = float(haversine_km(s_lat, s_lon, e_lat, e_lon))
            if net < p.min_leg_km:
                continue
            seg = g.iloc[i0 : i1 + 1]
            travel_days = int(moving[i0 : i1 + 1].sum())
            leg_id = f"{bird}:{len(legs):03d}"
            direction = "south" if e_lat < s_lat else "north"
            if p.northern_breeder:
                season = "autumn" if direction == "south" else "spring"
            else:
                season = "spring" if direction == "south" else "autumn"
            start_date = pd.Timestamp(g.at[i0, "date"])
            end_date = pd.Timestamp(g.at[i1, "date"])
            chain = g.iloc[s_idx : i1 + 1]
            distance = float(np.nansum(chain["shift_km"].to_numpy()[1:] * chain["gap_days"].to_numpy()[1:])) if len(chain) > 1 else 0.0
            legs.append({
                "leg_id": leg_id, "bird_id": bird, "species": g.at[i0, "species"],
                "start_date": start_date, "end_date": end_date,
                "n_days": int((end_date - start_date).days) + 1, "travel_days": travel_days,
                "pause_days": int((end_date - start_date).days) + 1 - travel_days,
                "start_lat": s_lat, "start_lon": s_lon, "end_lat": e_lat, "end_lon": e_lon,
                "distance_km": distance, "net_km": net,
                "bearing": float(bearing_deg(s_lat, s_lon, e_lat, e_lon)),
                "direction": direction, "season": season, "year": int(start_date.year),
            })
            # label phases and collect pauses
            mv = moving[i0 : i1 + 1]
            orig = seg["index"].to_numpy()
            phase.loc[orig[mv]] = "migration"
            phase.loc[orig[~mv]] = "stopover"
            run_start = None
            for k, is_move in enumerate(mv):
                if not is_move and run_start is None:
                    run_start = k
                if (is_move or k == len(mv) - 1) and run_start is not None:
                    run_end = k - 1 if is_move else k
                    if run_end >= run_start:
                        ps = seg.iloc[run_start : run_end + 1]
                        pauses.append({
                            "bird_id": bird, "species": g.at[i0, "species"], "leg_id": leg_id,
                            "start_date": pd.Timestamp(ps["date"].iloc[0]), "end_date": pd.Timestamp(ps["date"].iloc[-1]),
                            "days": int(len(ps)), "lat": float(ps["lat"].mean()), "lon": float(ps["lon"].mean()),
                        })
                    run_start = None

    legs_df = pd.DataFrame(legs, columns=LEG_COLUMNS)
    pauses_df = pd.DataFrame(pauses, columns=PAUSE_COLUMNS)
    out = daily.copy()
    out["phase"] = phase
    return legs_df, pauses_df, out
