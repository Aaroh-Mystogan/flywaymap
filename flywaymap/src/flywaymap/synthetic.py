"""Synthetic migratory-bird GPS tracks with KNOWN ground truth.

Why: real tracking data is licensed per study and cannot be shipped in a public
repository, and real data has no ground truth. These tracks let anyone run and
test the whole pipeline in seconds and check each method against planted answers:
stopover sites, departure dates, a weather rule for departures, and one detour.

The three species are INVENTED ("Demo Stork" etc.). Their waypoints are loosely
inspired by Europe-Africa flyways but they are not real data.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import Params
from .geo import bearing_deg, haversine_km
from .weather import tail_cross

HOURS = np.arange(0, 24, 3)

SPECIES = {
    "demo_stork": {
        "common": "Demo Stork (synthetic)",
        "waypoints": [(52.4, 13.3), (46.8, 20.5), (36.0, 36.5), (12.0, 30.5)],  # breeding, stop A, stop B, wintering
        "daily_km": 280, "spring_dep": 75, "autumn_dep": 240,
    },
    "demo_crane": {
        "common": "Demo Crane (synthetic)",
        "waypoints": [(61.0, 30.0), (46.8, 20.5), (38.5, 38.0), (11.0, 38.5)],  # shares stop A with the stork
        "daily_km": 270, "spring_dep": 70, "autumn_dep": 236,
    },
    "demo_osprey": {
        "common": "Demo Osprey (synthetic)",
        "waypoints": [(57.0, -3.5), (43.5, -1.5), (31.0, -6.0), (14.5, -16.5)],
        "daily_km": 260, "spring_dep": 85, "autumn_dep": 250,
    },
}
SITE_NAMES = ["breeding", "stopA", "stopB", "wintering"]


def _progress(h):
    return np.clip((np.asarray(h) - 8) / 9.0, 0.0, 1.0)


def _path(a, b, frac, bulge):
    d = b - a
    perp = np.array([-d[1], d[0]]) / (np.hypot(*d) + 1e-9)
    frac = np.asarray(frac)[:, None]
    return a + frac * d + bulge * np.sin(np.pi * frac) * perp


def _weather_series(rng, n):
    u = np.zeros(n)
    v = np.zeros(n)
    for k in range(1, n):
        u[k] = 0.7 * u[k - 1] + rng.normal(0, 2.0)
        v[k] = 0.7 * v[k - 1] + rng.normal(0, 2.0)
    tp = rng.exponential(1.0, n)
    return u, v, tp


def simulate_species(rng, key, spec, n_birds, years, detour=None):
    dates = pd.date_range(f"{years[0]}-01-01", f"{years[-1]}-12-31", freq="D")
    u, v, tp = _weather_series(rng, len(dates))
    wp = [np.array(w, float) for w in spec["waypoints"]]
    nominal = {
        "autumn": float(bearing_deg(*wp[0], *wp[3])),
        "spring": float(bearing_deg(*wp[3], *wp[0])),
    }
    code = key.replace("demo_", "")[:2].upper()
    recs, truth = [], []

    def tailwind_ok(idx, season):
        t, _ = tail_cross(u[idx], v[idx], nominal[season])
        return t >= 2.5

    for b in range(n_birds):
        bird = f"{code}{b + 1:02d}"
        sites = [w + rng.normal(0, 0.2, 2) for w in wp]
        daily_km = max(150.0, rng.normal(spec["daily_km"], 20))
        dep_off = {(y, s): int(round(rng.normal(0, 6))) for y in years for s in ("spring", "autumn")}
        i, site, going = 0, 3, "north"
        mig_start = None
        while i < len(dates):
            # ---------- stay at `site`
            if site in (0, 3):
                season = "spring" if site == 3 else "autumn"
                base = spec["spring_dep"] if site == 3 else spec["autumn_dep"]
                target = None
                for y in years:
                    t = pd.Timestamp(f"{y}-01-01") + pd.Timedelta(days=base - 1 + dep_off[(y, season)])
                    if t >= dates[i]:
                        target = int((t - dates[0]).days)
                        break
                if target is None:
                    leave = len(dates)
                else:
                    leave = target
                    while leave < min(target + 15, len(dates) - 1) and not tailwind_ok(leave, season):
                        leave += 1
                sigma = 0.08
            else:
                leave = i + int(rng.integers(3, 10))
                sigma = 0.03
            leave = min(leave, len(dates))
            for d in range(i, leave):
                pos = sites[site] + rng.normal(0, sigma, (len(HOURS), 2))
                recs.append((bird, key, d, pos, np.zeros(len(HOURS), bool)))
            if leave >= len(dates):
                break
            # ---------- travel to the next site
            nxt = site - 1 if going == "north" else site + 1
            if site in (0, 3):
                mig_start = (dates[leave], "spring" if site == 3 else "autumn")
            a, c = sites[site], sites[nxt]
            dist = float(haversine_km(a[0], a[1], c[0], c[1]))
            n_days = max(1, int(np.ceil(dist / daily_km)))
            bulge = rng.normal(0, 0.4)
            if detour and detour["bird"] == b and mig_start and mig_start[1] == detour["season"] and dates[leave].year == detour["year"]:
                bulge = 4.0
            for k in range(n_days):
                if leave + k >= len(dates):
                    break
                f0, f1 = k / n_days, (k + 1) / n_days
                fr = f0 + (f1 - f0) * _progress(HOURS)
                pos = _path(a, c, fr, bulge) + rng.normal(0, 0.0003, (len(HOURS), 2))
                moving = np.r_[False, np.diff(_progress(HOURS)) > 0]
                recs.append((bird, key, leave + k, pos, moving))
            i = leave + n_days
            site = nxt
            if site in (0, 3):
                if mig_start:
                    truth.append({"bird_id": bird, "species": key, "season": mig_start[1], "dep_date": mig_start[0], "arr_date": dates[min(i - 1, len(dates) - 1)]})
                going = "south" if site == 0 else "north"
    rows = []
    for bird, sp, d, pos, mv in recs:
        ts = dates[d] + pd.to_timedelta(HOURS, unit="h")
        rows.append(pd.DataFrame({"bird_id": bird, "species": sp, "timestamp": ts, "lat": pos[:, 0], "lon": pos[:, 1], "truth_moving": mv}))
    tracks = pd.concat(rows, ignore_index=True)
    wx_rows = pd.DataFrame([
        {"date": dates[k], "lat": round(float(w[0]) * 4) / 4, "lon": round(float(w[1]) * 4) / 4, "u10": u[k], "v10": v[k], "tp": tp[k]}
        for k in range(len(dates)) for w in wp
    ])
    return tracks, pd.DataFrame(truth), wx_rows


def make_dataset(p: Params | None = None, n_birds: int = 10, years=(2020, 2021), species=None):
    """Return ``(tracks, truth)``.

    ``truth`` is a dict with: ``stopovers`` (planted site coordinates),
    ``departures`` (planted migration start and end dates per bird), ``weather``
    (the wind and rain series, for the weather pilot), ``detour`` (which bird
    took a detour) and ``species`` (display names).
    """
    p = p or Params()
    rng = np.random.default_rng(p.seed)
    keys = species or list(SPECIES)
    detour = {"species": "demo_stork", "bird": n_birds - 1, "year": years[-1], "season": "autumn"}
    all_tracks, deps, wx = [], [], []
    for key in keys:
        tr, dp, w = simulate_species(rng, key, SPECIES[key], n_birds, list(years), detour if key == detour["species"] else None)
        all_tracks.append(tr)
        deps.append(dp)
        wx.append(w)
    tracks = pd.concat(all_tracks, ignore_index=True)
    # ---- realistic defects: dropped fixes, tag-off gaps, outliers, duplicates, flagged fixes
    keep = rng.random(len(tracks)) > 0.03
    tracks = tracks[keep].reset_index(drop=True)
    for (bird, yr), g in tracks.groupby(["bird_id", tracks["timestamp"].dt.year]):
        if rng.random() < 0.3:
            start = g["timestamp"].min() + pd.Timedelta(days=int(rng.integers(5, 300)))
            tracks = tracks.drop(g[(g["timestamp"] >= start) & (g["timestamp"] < start + pd.Timedelta(days=int(rng.integers(4, 7))))].index, errors="ignore")
    tracks = tracks.reset_index(drop=True)
    out_idx = rng.choice(len(tracks), size=max(1, int(0.001 * len(tracks))), replace=False)
    tracks.loc[out_idx, "lat"] += rng.choice([-1, 1], len(out_idx)) * rng.uniform(5, 10, len(out_idx))
    flag_idx = rng.choice(len(tracks), size=max(1, int(0.001 * len(tracks))), replace=False)
    tracks["visible"] = True
    tracks.loc[flag_idx, "visible"] = False
    dup = tracks.sample(frac=0.001, random_state=p.seed)
    tracks = pd.concat([tracks, dup], ignore_index=True).sort_values(["bird_id", "timestamp"]).reset_index(drop=True)
    stop_rows = []
    for key in keys:
        for k, w in enumerate(SPECIES[key]["waypoints"]):
            stop_rows.append({"species": key, "site": SITE_NAMES[k], "lat": w[0], "lon": w[1]})
    truth = {
        "stopovers": pd.DataFrame(stop_rows),
        "departures": pd.concat(deps, ignore_index=True),
        "weather": pd.concat(wx, ignore_index=True),
        "detour": {"species": detour["species"], "bird_id": f"{detour['species'].replace('demo_', '')[:2].upper()}{detour['bird'] + 1:02d}", "year": detour["year"], "season": detour["season"]},
        "species": {k: SPECIES[k]["common"] for k in keys},
    }
    return tracks, truth
