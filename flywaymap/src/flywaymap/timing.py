"""Migration timing: summaries from legs and a second, independent estimate from
change-point detection (PELT on the daily shift series)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import Params


def pelt_l2(signal: np.ndarray, penalty: float, min_size: int = 1) -> list[int]:
    """PELT change-point detection with an L2 (mean-shift) cost.

    Returns the sorted change-point indices; index ``k`` means a new segment
    starts at position ``k``. Follows Killick, Fearnhead and Eckley (2012).
    """
    x = np.asarray(signal, dtype=float)
    n = len(x)
    if n < 2 * min_size:
        return []
    cs = np.concatenate([[0.0], np.cumsum(x)])
    cs2 = np.concatenate([[0.0], np.cumsum(x * x)])

    def cost(a: int, b: int) -> float:  # segment x[a:b]
        s, s2, m = cs[b] - cs[a], cs2[b] - cs2[a], b - a
        return s2 - s * s / m

    f = np.full(n + 1, np.inf)
    f[0] = -penalty
    last = np.zeros(n + 1, dtype=int)
    cand = [0]
    for t in range(min_size, n + 1):
        valid = [s for s in cand if t - s >= min_size]
        if not valid:
            continue
        vals = [f[s] + cost(s, t) + penalty for s in valid]
        j = int(np.argmin(vals))
        f[t], last[t] = vals[j], valid[j]
        cand = [s for s, v in zip(valid, vals) if v - penalty <= f[t]] + [t]
    cps, t = [], n
    while t > 0:
        s = last[t]
        if s > 0:
            cps.append(int(s))
        t = s
    return sorted(cps)


def changepoint_departures(daily: pd.DataFrame, p: Params | None = None) -> pd.DataFrame:
    """Independent estimate of when each migration phase starts and ends.

    Runs PELT on each bird's daily ``shift_km`` series. A segment whose mean is
    at least half of ``move_km_per_day`` is a movement phase; movement phases
    separated by less than ``max_pause_days`` are merged. Returns one row per
    phase with bird_id, start_date, end_date.
    """
    p = p or Params()
    rows = []
    penalty = p.cp_penalty_scale * p.move_km_per_day ** 2
    for bird, g in daily.groupby("bird_id", sort=False):
        g = g.reset_index(drop=True)
        x = np.nan_to_num(g["shift_km"].to_numpy(), nan=0.0)
        if len(x) < 6:
            continue
        cps = [0] + pelt_l2(x, penalty) + [len(x)]
        phases = []
        for a, b in zip(cps[:-1], cps[1:]):
            if x[a:b].mean() >= 0.5 * p.move_km_per_day and (b - a) >= 2:
                phases.append([a, b - 1])
        merged = []
        for a, b in phases:
            if merged and (g.at[a, "date"] - g.at[merged[-1][1], "date"]).days <= p.max_pause_days:
                merged[-1][1] = b
            else:
                merged.append([a, b])
        for a, b in merged:
            rows.append({"bird_id": bird, "start_date": g.at[a, "date"], "end_date": g.at[b, "date"]})
    return pd.DataFrame(rows, columns=["bird_id", "start_date", "end_date"])


def compare_departures(legs: pd.DataFrame, cp: pd.DataFrame, tol_days: int = 3) -> dict:
    """How well do the two timing methods agree? Matches each leg to the nearest
    change-point phase of the same bird."""
    if legs.empty:
        return {"n_legs": 0, "matched_fraction": float("nan"), "median_abs_error_days": float("nan")}
    errs = []
    for _, leg in legs.iterrows():
        c = cp[cp["bird_id"] == leg["bird_id"]]
        if c.empty:
            continue
        e = (c["start_date"] - leg["start_date"]).dt.days.abs()
        errs.append(int(e.min()))
    errs = np.array(errs, dtype=float)
    return {
        "n_legs": int(len(legs)),
        "matched_fraction": float(np.mean(errs <= tol_days)) if len(errs) else float("nan"),
        "median_abs_error_days": float(np.median(errs)) if len(errs) else float("nan"),
    }


def timing_summary(legs: pd.DataFrame) -> pd.DataFrame:
    """Per species and season: median departure/arrival day-of-year and the share
    of tracked bird-years that were migrating in each month."""
    rows = []
    for (sp, season), g in legs.groupby(["species", "season"]):
        dep = g["start_date"].dt.dayofyear
        arr = g["end_date"].dt.dayofyear
        n_by = g[["bird_id", "year"]].drop_duplicates().shape[0]
        months = np.zeros(12)
        for _, leg in g.iterrows():
            for m in pd.period_range(leg["start_date"], leg["end_date"], freq="M").month:
                months[m - 1] += 1
        rows.append({
            "species": sp, "season": season, "n_legs": int(len(g)), "n_bird_years": int(n_by),
            "dep_doy_median": float(dep.median()), "dep_doy_q25": float(dep.quantile(0.25)), "dep_doy_q75": float(dep.quantile(0.75)),
            "arr_doy_median": float(arr.median()), "median_days": float(g["n_days"].median()),
            "monthly_share": [round(float(v) / max(len(g), 1), 3) for v in months],
        })
    return pd.DataFrame(rows)
