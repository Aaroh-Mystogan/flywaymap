"""End-to-end pipeline: raw fixes in, every analysis table out."""
from __future__ import annotations

import time

import pandas as pd

from . import behavior, clean, features, legs as legs_mod, nearme, outliers, patterns, routes, stopovers, timing, weather
from .config import Params


def run(tracks: pd.DataFrame, p: Params | None = None, weather_df: pd.DataFrame | None = None,
        sightings: pd.DataFrame | None = None, species_names: dict | None = None, verbose: bool = False) -> dict:
    """Run the full analysis and return a dict of results.

    Keys: params, clean_report, fixes, daily, legs, pauses, cp_phases, timing,
    stops (ST-DBSCAN), stops_hotspot, hotspots, polylines, routes, route_geoms,
    route_quality, deviation, lof, states, occurrence, cooccurrence, sequences,
    patterns, weather (if weather_df given), species_names.
    """
    p = p or Params()
    t0 = time.time()

    def log(msg):
        if verbose:
            print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)

    r: dict = {"params": p}
    fixes, r["clean_report"] = clean.clean_tracks(tracks, p)
    log(f"cleaned: {r['clean_report']['n_output']} fixes, {r['clean_report']['n_birds']} birds")
    fixes = clean.thin_to_interval(fixes, p.resample_hours)
    fixes = features.add_step_features(fixes)
    r["fixes"] = fixes
    daily = features.daily_table(fixes, p)
    legs, pauses, daily = legs_mod.detect_legs(daily, p)
    r["daily"], r["legs"], r["pauses"] = daily, legs, pauses
    log(f"{len(legs)} migration legs, {len(pauses)} residence-time stopovers")
    r["cp_phases"] = timing.changepoint_departures(daily, p)
    r["timing"] = timing.timing_summary(legs)

    st = stopovers.st_dbscan_stopovers(fixes, p)
    parts, hot = [], []
    for sp, g in st.groupby("species"):
        s2, h = stopovers.hotspots(g, sp, p)
        s2["species"] = sp
        parts.append(s2)
        h["species"] = sp
        hot.append(h)
    r["stops"] = st
    r["stops_hotspot"] = pd.concat(parts, ignore_index=True) if parts else st.iloc[0:0].assign(hotspot_id=None)
    r["hotspots"] = pd.concat(hot, ignore_index=True) if hot else pd.DataFrame()
    log(f"{len(r['hotspots'])} stopover hotspots")

    polylines = routes.leg_polylines(daily, legs, p)
    legs_r, routes_t, geoms, quality = routes.build_routes(legs, polylines, p)
    r["polylines"], r["legs"], r["routes"], r["route_geoms"], r["route_quality"] = polylines, legs_r, routes_t, geoms, quality
    r["deviation"] = outliers.route_deviation(legs_r, polylines, geoms, routes_t, p)
    r["lof"] = outliers.lof_legs(legs_r)
    log(f"{len(routes_t)} routes")

    r["states"] = {m: behavior.fit_states(fixes, m, seed=p.seed) for m in ("kmeans", "gmm")}

    occ = nearme.occurrence_table(daily, p)
    if sightings is not None:
        occ = nearme.combine(occ, nearme.sightings_scores(sightings, p))
    r["occurrence"] = occ
    r["cooccurrence"] = patterns.species_cooccurrence(occ)
    seqs = patterns.hotspot_sequences(r["stops_hotspot"], legs_r)
    r["sequences"] = seqs
    r["patterns"] = patterns.prefixspan(seqs, min_support=max(2, len(seqs) // 4), max_len=4)
    log("near-me table and patterns done")

    if weather_df is not None:
        dw = weather.annotate_daily(daily, weather_df)
        ds = weather.departure_dataset(legs_r, dw)
        r["weather"] = {"dataset": ds, "model": weather.departure_model(ds, seed=p.seed)}
        log("weather model done")
    r["species_names"] = species_names or {s: s for s in daily["species"].unique()}
    return r
