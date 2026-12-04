"""Mine migration from GBIF sightings for every species in the cube (population level, not individual birds).

Input : top500_gbif/cube/*.zip  (two GBIF SQL downloads made with pipeline/gbif_cube.py)
          species cube: speciesKey, month, lat1, lon1, n         (sightings of the species in a 1-degree cell)
          effort cube : month, lat1, lon1, n_all, n_species      (sightings of ALL birds in the cell)
Output: site/data/gbif/<speciesKey>.json      monthly grid + migration paths + timing for the website
        clean/report/sightings_mining.csv     one row per species (every number used)
        clean/report/sightings_vs_gps.csv     cross-check against GPS-tagged species
        clean/report/sightings_regions.csv    one row per species x flyway region
        clean/logs/sightings_mining.log       (through build_all's logger)

Method (per species):
 1. Effort correction: rel = n / n_all for each cell-month (cells with fewer than MIN_EFFORT bird records are dropped,
    they are too noisy). This removes "lots of birders here" bias.
 2. Flyway regions: Americas (lon < -25), Africa-Europe (-25..60), Asia-Australasia (>= 60). A region is kept if it
    holds >= 10 % of the species' effort-corrected, area-weighted abundance.
 3. Migration path: for every month the abundance-weighted centre (weights rel x cos(lat)) of each region; the
    12 monthly centres form the population's path. lat_amp = north-south span of the path.
 4. Timing: summer range = cells with high abundance in Jun-Jul (north) / winter range = Dec-Jan. For every month the
    share of the species' abundance inside the summer range; arrival = first month >= 50 % of its peak, departure =
    last such month. If the share never drops below half its peak the population is "present all year".
 5. Seasonality = abundance-weighted mean, over cells, of the coefficient of variation of rel across the 12 months.
 6. Classification: k-means (k=3) on standardised [seasonality, lat_amp] -> resident / partial / strong migrant,
    clusters named by mean seasonality (same rule as pipeline/mine_gbif.py, but on the 1-degree grid).
"""
from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CUBE = ROOT / "top500_gbif" / "cube"
OUT = ROOT / "site" / "data" / "gbif"
REPORT = ROOT / "clean" / "report"
MIN_EFFORT = 20          # min. all-bird records in a cell-month
MIN_REGION_SHARE = 0.10
MAX_CELLS_PER_MONTH = 1500
REGIONS = (("Americas", -180, -25), ("Africa-Europe", -25, 60), ("Asia-Australasia", 60, 180.01))
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _read_zip(p: Path) -> pd.DataFrame:
    with zipfile.ZipFile(p) as z:
        name = next(n for n in z.namelist() if n.lower().endswith((".csv", ".tsv", ".txt")) or "." not in n)
        with z.open(name) as f:
            df = pd.read_csv(io.TextIOWrapper(f, encoding="utf-8"), sep="\t", low_memory=False)
    df.columns = [c.strip().strip('"').lower() for c in df.columns]
    return df


def load_cubes(log=print) -> tuple[pd.DataFrame, pd.DataFrame, dict] | None:
    zips = sorted(CUBE.glob("*.zip")) if CUBE.exists() else []
    sp = eff = None
    meta = {}
    for z in zips:
        df = _read_zip(z)
        cols = set(df.columns)
        if "specieskey" in cols:
            sp = df.rename(columns={"specieskey": "key"})
            meta["species_zip"] = z.name
        elif "n_all" in cols:
            eff = df
            meta["effort_zip"] = z.name
        else:
            log(f"  sightings: {z.name} has unexpected columns {sorted(cols)}; ignored")
    if sp is None or eff is None:
        log(f"  sightings: cube files not found in {CUBE} (need the species and the effort download) - skipping sightings mining")
        return None
    for d in (sp, eff):
        for c in ("month", "lat1", "lon1"):
            d[c] = pd.to_numeric(d[c], errors="coerce")
        d.dropna(subset=["month", "lat1", "lon1"], inplace=True)
        d[["month", "lat1", "lon1"]] = d[["month", "lat1", "lon1"]].astype(int)
    sp["key"] = sp["key"].astype("int64").astype(str)
    meta.update({"species_rows": len(sp), "species_records": int(sp["n"].sum()), "species_keys": int(sp["key"].nunique()),
                 "effort_rows": len(eff), "effort_records": int(eff["n_all"].sum())})
    req = CUBE / "requests.json"
    if req.exists():
        meta["gbif_requests"] = json.loads(req.read_text())
    return sp, eff, meta


def _circ_mean_lon(lon, w):
    a = np.deg2rad(lon)
    return float(np.rad2deg(np.arctan2(np.sum(w * np.sin(a)), np.sum(w * np.cos(a)))))


def _haversine(lat1, lon1, lat2, lon2):
    p = np.pi / 180
    a = np.sin((lat2 - lat1) * p / 2) ** 2 + np.cos(lat1 * p) * np.cos(lat2 * p) * np.sin((lon2 - lon1) * p / 2) ** 2
    return 12742 * np.arcsin(np.sqrt(a))


def mine_one(g: pd.DataFrame) -> dict:
    g = g.copy()
    g["clat"], g["clon"] = g["lat1"] + 0.5, g["lon1"] + 0.5
    g["w"] = g["rel"] * np.cos(np.deg2rad(g["clat"]))
    out = {"regions": [], "n_cells": int(g[["lat1", "lon1"]].drop_duplicates().shape[0]), "records": int(g["n"].sum())}
    # seasonality per cell (cells seen in at least 3 months with >= 20 records in the year)
    piv = g.pivot_table(index=["lat1", "lon1"], columns="month", values="rel", aggfunc="sum", fill_value=0).reindex(columns=range(1, 13), fill_value=0)
    nrec = g.groupby(["lat1", "lon1"])["n"].sum().reindex(piv.index)
    ok = ((piv > 0).sum(axis=1) >= 3) & (nrec >= 20)
    if ok.any():
        m = piv[ok].to_numpy()
        cv = m.std(axis=1) / np.maximum(m.mean(axis=1), 1e-12)
        out["seasonality"] = float(np.average(cv, weights=m.mean(axis=1)))
    else:
        out["seasonality"] = float("nan")
    tot = g["w"].sum()
    for name, lo, hi in REGIONS:
        r = g[(g["clon"] >= lo) & (g["clon"] < hi)]
        share = float(r["w"].sum() / tot) if tot > 0 else 0
        if share < MIN_REGION_SHARE or r["month"].nunique() < 6:
            continue
        path = []
        for mth, h in r.groupby("month"):
            if len(h) < 3:
                continue
            path.append([int(mth), round(float(np.average(h["clat"], weights=h["w"])), 2), round(_circ_mean_lon(h["clon"], h["w"]), 2),
                         float(h["w"].sum())])
        if len(path) < 6:
            continue
        mx = max(p[3] for p in path)
        for p in path:
            p[3] = round(p[3] / mx, 3)
        lats = [p[1] for p in path]
        legs_km = [float(_haversine(a[1], a[2], b[1], b[2])) for a, b in zip(path, path[1:] + path[:1]) if (b[0] - a[0]) % 12 == 1]
        reg = {"region": name, "share": round(share, 3), "path": path, "lat_amp": round(max(lats) - min(lats), 1),
               "max_month_shift_km": round(max(legs_km), 0) if legs_km else None,
               "path_km_per_year": round(sum(legs_km), 0) if legs_km else None}
        # timing relative to the summer (Jun-Jul) and winter (Dec-Jan) ranges
        for label, months in (("summer", (6, 7)), ("winter", (12, 1))):
            s = r[r["month"].isin(months)].groupby(["lat1", "lon1"])["w"].sum()
            if s.empty:
                continue
            core = set(s[s >= s.quantile(0.7)].index)
            frac = []
            for mth in range(1, 13):
                h = r[r["month"] == mth]
                if h.empty or h["w"].sum() == 0:
                    frac.append(np.nan)
                    continue
                inside = h[[ (a, b) in core for a, b in zip(h["lat1"], h["lon1"])]]["w"].sum()
                frac.append(float(inside / h["w"].sum()))
            f = np.array(frac)
            if np.all(np.isnan(f)):
                continue
            peak = np.nanmax(f)
            present = f >= 0.5 * peak
            hs = r[r["month"].isin(months)]
            reg[f"{label}_centre"] = [round(float(np.average(hs["clat"], weights=hs["w"])), 2), round(_circ_mean_lon(hs["clon"], hs["w"]), 2)]
            reg[f"{label}_share_by_month"] = [None if np.isnan(x) else round(x, 3) for x in f]
            if np.nanmin(f) >= 0.5 * peak:
                reg[f"{label}_timing"] = "present all year"
            else:
                start = months[0]
                order = [((start - 1 + k) % 12) + 1 for k in range(-6, 6)]  # months around the season, in calendar order
                inn = [mm for mm in order if present[mm - 1]]
                reg[f"{label}_timing"] = f"{MONTHS[inn[0] - 1]}-{MONTHS[inn[-1] - 1]}" if inn else "unclear"
                reg[f"{label}_arrive"], reg[f"{label}_leave"] = (inn[0], inn[-1]) if inn else (None, None)
        out["regions"].append(reg)
    out["lat_amp"] = max([x["lat_amp"] for x in out["regions"]], default=float("nan"))
    # grid for the map: rel normalised to the species' 99th percentile, top cells per month
    q = g["rel"].quantile(0.99) or g["rel"].max()
    grid = {}
    for mth, h in g.groupby("month"):
        h = h.nlargest(MAX_CELLS_PER_MONTH, "rel")
        grid[int(mth)] = [[int(a), int(b), round(min(1.0, float(v) / q), 3)] for a, b, v in zip(h["lat1"], h["lon1"], h["rel"])]
    out["grid"] = grid
    return out


def classify(rows: pd.DataFrame) -> pd.Series:
    from sklearn.cluster import KMeans
    from sklearn.preprocessing import StandardScaler
    ok = rows[["seasonality", "lat_amp"]].notna().all(axis=1)
    cls = pd.Series("", index=rows.index)
    if ok.sum() >= 10:
        z = StandardScaler().fit_transform(rows.loc[ok, ["seasonality", "lat_amp"]])
        km = KMeans(3, n_init=10, random_state=0).fit(z)
        lab = pd.Series(km.labels_, index=rows.index[ok])
        order = rows.loc[ok].groupby(lab)["seasonality"].mean().sort_values().index.tolist()
        names = {order[0]: "Resident / year-round", order[1]: "Partial migrant", order[2]: "Strong migrant"}
        cls.loc[ok] = lab.map(names)
    return cls


def run(log=print, event=lambda *a, **k: None) -> dict | None:
    t0 = time.time()
    got = load_cubes(log)
    if got is None:
        return None
    sp, eff, meta = got
    log(f"  sightings: species cube {meta['species_rows']:,} rows ({meta['species_records']:,} sightings, {meta['species_keys']} species); "
        f"effort cube {meta['effort_rows']:,} rows ({meta['effort_records']:,} bird sightings)")
    e = eff[eff["n_all"] >= MIN_EFFORT][["month", "lat1", "lon1", "n_all"]]
    d = sp.merge(e, on=["month", "lat1", "lon1"], how="inner")
    dropped = int(sp["n"].sum() - d["n"].sum())
    d["rel"] = d["n"] / d["n_all"]
    meta.update({"min_effort": MIN_EFFORT, "effort_cells_kept": len(e), "effort_cells_dropped": int(len(eff) - len(e)),
                 "species_sightings_in_dropped_cells": dropped})
    log(f"  sightings: effort correction keeps {len(e):,} cell-months with >= {MIN_EFFORT} bird records "
        f"(drops {len(eff) - len(e):,}); {dropped:,} species sightings were in dropped cells")
    names = pd.read_csv(ROOT / "top500_gbif" / "species_top500.csv", dtype={"speciesKey": str}).set_index("speciesKey")
    gnames = {}
    p = ROOT / "clean" / "gbif_names.json"
    if p.exists():
        for sci, v in json.loads(p.read_text(encoding="utf-8")).items():
            if v and v.get("key"):
                gnames[str(v["key"])] = (sci, v.get("common", ""))
    OUT.mkdir(parents=True, exist_ok=True)
    rows, regs = [], []
    results = {}
    for k, (key, g) in enumerate(d.groupby("key"), 1):
        try:
            r = mine_one(g)
        except Exception as ex:
            log(f"  sightings: FAILED {key}: {type(ex).__name__}: {ex}")
            continue
        sci = names["scientificName"].get(key) or gnames.get(key, (key, ""))[0]
        common = names["commonName"].get(key) if key in names.index else gnames.get(key, ("", ""))[1]
        r.update({"k": key, "sci": sci, "common": common if isinstance(common, str) else ""})
        results[key] = r
        main = max(r["regions"], key=lambda x: x["share"]) if r["regions"] else {}
        rows.append({"speciesKey": key, "scientificName": sci, "commonName": r["common"], "records_used": r["records"], "cells": r["n_cells"],
                     "seasonality": round(r["seasonality"], 3) if r["seasonality"] == r["seasonality"] else None,
                     "lat_amp": r["lat_amp"], "regions": "; ".join(f"{x['region']} {x['share']:.0%}" for x in r["regions"]),
                     "main_region": main.get("region"), "summer_timing": main.get("summer_timing"), "winter_timing": main.get("winter_timing"),
                     "summer_centre": main.get("summer_centre"), "winter_centre": main.get("winter_centre"),
                     "path_km_per_year": main.get("path_km_per_year")})
        for x in r["regions"]:
            regs.append({"speciesKey": key, "scientificName": sci, **{kk: (json.dumps(v) if isinstance(v, list) else v) for kk, v in x.items()}})
        if k % 50 == 0:
            log(f"  sightings: {k} species mined")
    tab = pd.DataFrame(rows)
    tab["class"] = classify(tab) if len(tab) else []
    for _, row in tab.iterrows():
        res = results[row["speciesKey"]]
        res["cls"] = row["class"]
        (OUT / f"{row['speciesKey']}.json").write_text(json.dumps(res, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    REPORT.mkdir(parents=True, exist_ok=True)
    tab.to_csv(REPORT / "sightings_mining.csv", index=False)
    pd.DataFrame(regs).to_csv(REPORT / "sightings_regions.csv", index=False)
    # cross-check with GPS species: do sightings and tags agree on "migrant"?
    gps_p = ROOT / "clean" / "gps_species_summary.csv"
    if gps_p.exists() and len(tab):
        gps = pd.read_csv(gps_p)
        x = tab.merge(gps, left_on="scientificName", right_on="species")
        if len(x):
            x["gps_migrant"] = (x["legs"] > 0) & (x["lat_range"].fillna(0) >= 10)
            x["sightings_migrant"] = x["class"].isin(["Strong migrant", "Partial migrant"])
            x[["scientificName", "commonName", "class", "seasonality", "lat_amp_x" if "lat_amp_x" in x else "lat_amp", "birds", "legs", "lat_range",
               "gps_migrant", "sightings_migrant"]].to_csv(REPORT / "sightings_vs_gps.csv", index=False)
            agree = float((x["gps_migrant"] == x["sightings_migrant"]).mean())
            meta["gps_crosscheck"] = {"species": int(len(x)), "agreement": round(agree, 3),
                                      "gps_migrant_but_sightings_resident": x[x["gps_migrant"] & ~x["sightings_migrant"]]["scientificName"].tolist(),
                                      "sightings_migrant_but_no_gps_legs": x[~x["gps_migrant"] & x["sightings_migrant"]]["scientificName"].tolist()}
            log(f"  sightings vs GPS: {len(x)} species in both; migrant/non-migrant agreement {agree:.0%}")
    meta.update({"species_mined": len(tab), "class_counts": tab["class"].value_counts().to_dict() if len(tab) else {},
                 "regions_counts": pd.DataFrame(regs)["region"].value_counts().to_dict() if regs else {},
                 "seconds": round(time.time() - t0, 1)})
    log(f"  sightings: {len(tab)} species mined in {meta['seconds']} s; classes {meta['class_counts']}; flyway regions {meta['regions_counts']}")
    event("sightings_mined", **{k: v for k, v in meta.items() if k != "gbif_requests"})
    (REPORT / "sightings_meta.json").write_text(json.dumps(meta, indent=1, default=str))
    return {"meta": meta, "table": tab}


if __name__ == "__main__":
    run()
