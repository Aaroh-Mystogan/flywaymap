"""Write the static data files the web app reads. Only derived products are
exported (routes, hotspots, timing, near-me scores): never raw GPS fixes."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

SCHEMA_VERSION = 1


def _round(a, n=3):
    return [round(float(x), n) for x in a]


def build_payload(r: dict) -> dict:
    """Turn pipeline results into one JSON-serialisable dict."""
    p = r["params"]
    names = r["species_names"]
    species = sorted(r["daily"]["species"].unique())
    sp_index = {s: k for k, s in enumerate(species)}

    routes = []
    for _, row in r["routes"].iterrows():
        lat, lon = r["route_geoms"][row["route_id"]]
        routes.append({
            "id": row["route_id"], "species": row["species"], "season": row["season"],
            "n_legs": int(row["n_legs"]), "n_birds": int(row["n_birds"]),
            "dep_doy": float(row["dep_doy_median"]), "arr_doy": float(row["arr_doy_median"]),
            "length_km": round(float(row["length_km"]), 1), "corridor_km": round(float(row["corridor_km"]), 1),
            "coords": [[round(float(a), 3), round(float(b), 3)] for a, b in zip(lat, lon)],  # [lat, lon]
        })
    hot = [{"id": h.hotspot_id, "species": h.species, "lat": round(h.lat, 3), "lon": round(h.lon, 3),
            "n_birds": int(h.n_birds), "n_visits": int(h.n_visits), "median_days": round(float(h.median_days), 1),
            "months": [int(m) for m in h.months]} for h in r["hotspots"].itertuples()]
    timing = [{"species": t.species, "season": t.season, "n_legs": int(t.n_legs),
               "dep_doy_median": float(t.dep_doy_median), "dep_doy_q25": float(t.dep_doy_q25), "dep_doy_q75": float(t.dep_doy_q75),
               "arr_doy_median": float(t.arr_doy_median), "median_days": float(t.median_days),
               "monthly_share": _round(t.monthly_share, 3)} for t in r["timing"].itertuples()]
    occ = r["occurrence"]
    phase_code = {"m": 0, "s": 1, "r": 2}
    rows = [[sp_index[x.species], int(x.i), int(x.j), int(x.week), round(float(x.score), 4), phase_code.get(x.phase, 0),
             int(x.n_birds), int(x.n_total)] for x in occ.itertuples()]
    return {
        "schema": SCHEMA_VERSION,
        "species": [{"code": s, "name": names.get(s, s)} for s in species],
        "params": {"cell_deg": p.cell_deg, "near_radius_cells": p.near_radius_cells, "week_radius": p.week_radius},
        "routes": routes, "hotspots": hot, "timing": timing,
        "nearme_columns": ["species_idx", "i", "j", "week", "score", "phase", "n_birds", "n_total"],
        "nearme": rows,
        "note": "Derived products only. No raw GPS fixes are included.",
    }


def write_web_data(r: dict, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "flyway.json"
    path.write_text(json.dumps(build_payload(r), separators=(",", ":")))
    return path


def write_tables(r: dict, out_dir: str | Path) -> list[Path]:
    """CSV copies of the main result tables for people who want to analyse them further."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for k in ("legs", "pauses", "routes", "hotspots", "timing", "deviation", "occurrence", "cooccurrence"):
        t = r[k].copy()
        for c in t.columns:  # list-valued columns -> text
            if t[c].map(lambda v: isinstance(v, (list, tuple, np.ndarray))).any():
                t[c] = t[c].map(lambda v: json.dumps(list(map(float, v))) if isinstance(v, (list, tuple, np.ndarray)) else v)
        f = out / f"{k}.csv"
        t.to_csv(f, index=False)
        paths.append(f)
    (out / "clean_report.json").write_text(json.dumps(r["clean_report"], indent=2))
    r["params"].to_json(out / "params.json")
    return paths
