"""Build everything for the website from all downloaded data.

    python pipeline/build_all.py                # full build (resumable)
    python pipeline/build_all.py --workers 4    # parallel extraction
    python pipeline/build_all.py --species "Ciconia ciconia"   # re-mine one species
    python pipeline/build_all.py --offline      # skip GBIF name lookups

Stage 1  extract   every Movebank / Zenodo location file -> clean/extracted/*.csv.gz
                   (filters flagged / impossible fixes, Argos classes 0/A/B/Z, thins to 1 fix per 3 h per bird)
Stage 2  partition extracted rows by species -> clean/by_species/<species>.csv.gz
Stage 3  mine      each species with the FlywayMap package (cleaning, legs, ST-DBSCAN stopovers, hotspots,
                   DTW route clustering, timing, outliers, near-me table) -> site/data/sp/<species>.json
Stage 4  combine   GPS species + GBIF top-500 sightings + migrant classification -> site/data/*.json

Stages 1 and 3 skip work that is already done, so the script can be stopped and restarted.
Delete clean/extracted (or clean/by_species) to force a redo.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
import sys
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "flywaymap" / "src"))

CLEAN = ROOT / "clean"
EXTRACT = CLEAN / "extracted"
BYSP = CLEAN / "by_species"
SITE_DATA = ROOT / "site" / "data"
THIN_HOURS = 3

COLS = {
    "timestamp": "timestamp", "location-long": "lon", "location-lat": "lat",
    "individual-local-identifier": "ind", "tag-local-identifier": "tag",
    "individual-taxon-canonical-name": "species", "visible": "visible", "sensor-type": "sensor",
    "argos:lc": "lc", "manually-marked-outlier": "o1", "algorithm-marked-outlier": "o2", "import-marked-outlier": "o3",
}
BAD_ARGOS_LC = {"0", "A", "B", "Z"}  # Argos location classes with large or unknown error
SKIP_NAME = re.compile(r"reference-data|readme|metadata|__macosx|twilight|light-level|acceleration|accelerometer|"
                       r"magnetometer|gyro|-acc[.-]|behaviour_data|rscripts|\.r$|\.pdf$|\.jpe?g$", re.I)
# Non-bird taxa that appear in a few mixed studies (used when the GBIF lookup is offline)
NON_BIRD_GENERA = {"Antidorcas", "Canis", "Chelonoidis", "Loxodonta", "Mirounga", "Syncerus", "Zalophus",
                   "Panthera", "Ursus", "Cervus", "Capra", "Ovis", "Equus", "Homo", "Pteropus", "Eidolon",
                   "Myotis", "Nyctalus", "Chelonia", "Caretta", "Dermochelys", "Lepidochelys", "Rangifer"}


RUN_ID = time.strftime("%Y%m%d_%H%M%S")
LOGS = CLEAN / "logs"
REPORT = CLEAN / "report"
_LOG_FH = None


def start_logging(argv: list[str]) -> dict:
    """Every console line also goes to clean/logs/build_<run>.log; structured events go to clean/logs/events.jsonl."""
    global _LOG_FH
    import platform
    LOGS.mkdir(parents=True, exist_ok=True)
    _LOG_FH = open(LOGS / f"build_{RUN_ID}.log", "a", encoding="utf-8")
    env = {"run_id": RUN_ID, "command": "python pipeline/build_all.py " + " ".join(argv), "python": sys.version.split()[0],
           "platform": platform.platform(), "machine": platform.machine(), "cpu_count": __import__("os").cpu_count(),
           "numpy": np.__version__, "pandas": pd.__version__, "root": str(ROOT)}
    try:
        import scipy, sklearn
        env["scipy"], env["scikit_learn"] = scipy.__version__, sklearn.__version__
    except Exception:
        pass
    log(f"run {RUN_ID} started")
    for k, v in env.items():
        log(f"  {k}: {v}")
    event("run_start", **env)
    return env


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    if _LOG_FH:
        _LOG_FH.write(line + "\n")
        _LOG_FH.flush()


def event(kind: str, **data) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / "events.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"run": RUN_ID, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, **data}, default=str) + "\n")


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")


def study_key(folder: str) -> str:
    return hashlib.md5(folder.encode()).hexdigest()[:6]


# --------------------------------------------------------------------------- stage 1: extract
SKIPPED: list[dict] = []


def find_sources() -> list[tuple[str, Path]]:
    """All candidate data files. Files skipped by name are recorded in SKIPPED with the reason."""
    out = []
    SKIPPED.clear()

    def consider(folder, f, exts):
        if not f.is_file():
            return
        if f.suffix.lower() not in exts:
            SKIPPED.append({"study_folder": folder, "file": f.name, "bytes": f.stat().st_size, "reason": f"file type {f.suffix or '(none)'}"})
        elif SKIP_NAME.search(f.name):
            SKIPPED.append({"study_folder": folder, "file": f.name, "bytes": f.stat().st_size,
                            "reason": "name says it is not a location file (" + SKIP_NAME.search(f.name).group(0) + ")"})
        else:
            out.append((folder, f))

    repo = ROOT / "movebank_repo" / "data"
    if repo.exists():
        for f in sorted(repo.rglob("*")):
            consider(f.relative_to(repo).parts[0], f, (".csv", ".gz", ".zip"))
    for folder in ("white_stork_argos", "lbbg_juvenile", "medgull_antwerpen"):
        d = ROOT / folder
        if d.exists():
            for f in sorted(d.iterdir()):
                consider(folder, f, (".csv", ".gz"))
    return out


def _text_streams(path: Path):
    """Yield (name, text stream) for a .csv, .csv.gz or a .zip holding CSV files."""
    name = path.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            for inner in z.namelist():
                low = inner.lower()
                if low.endswith(".csv") and "__macosx" not in low and not SKIP_NAME.search(Path(inner).name):
                    with z.open(inner) as raw:
                        yield inner, io.TextIOWrapper(raw, encoding="utf-8-sig", errors="replace", newline="")
    elif name.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8-sig", errors="replace", newline="") as f:
            yield path.name, f
    else:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
            yield path.name, f


FILTERS = ["rows_read", "removed_hidden_visible_false", "removed_marked_outlier", "removed_argos_class_0_A_B_Z",
           "removed_bad_timestamp", "removed_bad_coordinates", "removed_zero_zero", "removed_no_animal_id",
           "removed_no_species", "removed_thinning_3h"]


def _clean_chunk(ch: pd.DataFrame, skey: str, st: dict) -> pd.DataFrame:
    """Filter one chunk and count every removal reason into ``st`` (applied in this order)."""
    ch = ch.rename(columns=COLS)
    st["rows_read"] += len(ch)
    if "visible" in ch:
        m = ch["visible"].astype(str).str.lower().eq("false")
        st["removed_hidden_visible_false"] += int(m.sum())
        ch = ch[~m]
    m = pd.Series(False, index=ch.index)
    for c in ("o1", "o2", "o3"):
        if c in ch:
            m |= ch[c].astype(str).str.lower().eq("true")
    st["removed_marked_outlier"] += int(m.sum())
    ch = ch[~m]
    if "lc" in ch:
        m = ch["lc"].astype(str).str.strip().str.upper().isin(BAD_ARGOS_LC)
        st["removed_argos_class_0_A_B_Z"] += int(m.sum())
        ch = ch[~m]
    lat = pd.to_numeric(ch["lat"], errors="coerce")
    lon = pd.to_numeric(ch["lon"], errors="coerce")
    ts = pd.to_datetime(ch["timestamp"].astype(str).str.slice(0, 19), format="%Y-%m-%d %H:%M:%S", errors="coerce")
    ind = ch["ind"] if "ind" in ch else ch.get("tag")
    if ind is None:
        st["removed_no_animal_id"] += len(ch)
        return pd.DataFrame()
    ind = ind.where(ind.notna(), ch.get("tag"))
    sp = ch["species"] if "species" in ch else pd.Series(np.nan, index=ch.index)
    df = pd.DataFrame({"bird_id": skey + ":" + ind.astype(str), "species": sp.astype(str).str.strip(),
                       "timestamp": ts, "lat": lat, "lon": lon,
                       "sensor": ch["sensor"].astype(str) if "sensor" in ch else "unknown"})
    for name, bad in (("removed_bad_timestamp", df["timestamp"].isna()),
                      ("removed_bad_coordinates", ~(df["lat"].between(-90, 90) & df["lon"].between(-180, 180))),
                      ("removed_zero_zero", (df["lat"] == 0) & (df["lon"] == 0)),
                      ("removed_no_animal_id", pd.Series(ind.isna().to_numpy(), index=df.index)),
                      ("removed_no_species", df["species"].isin(["nan", "", "None"]))):
        bad = bad.reindex(df.index, fill_value=False)
        st[name] += int(bad.sum())
        df = df[~bad]
        ind = ind.reindex(df.index)
    secs = (df["timestamp"] - pd.Timestamp("1970-01-01")).dt.total_seconds()
    df = df.assign(_bin=(secs // (THIN_HOURS * 3600)).astype("int64"))
    n = len(df)
    df = df.drop_duplicates(["bird_id", "_bin"])
    st["removed_thinning_3h"] += n - len(df)
    return df


def extract_one(job: tuple[str, str]) -> dict:
    folder, path_s = job
    path = Path(path_s)
    out = EXTRACT / f"{study_key(folder)}_{hashlib.md5(path.name.encode()).hexdigest()[:8]}.csv.gz"
    t0 = time.time()
    st = dict.fromkeys(FILTERS, 0)
    info = {"study_folder": folder, "file": path.name, "out": out.name, "bytes": path.stat().st_size, "rows_in": 0, "rows_out": 0,
            "species": {}, "sensors": {}, "status": "ok", "inner_files": [], "columns_used": [], "skipped_inner": [],
            "n_birds": 0, "first_fix": "", "last_fix": "", "seconds": 0.0}
    if out.exists():
        info["status"] = "cached"
        return info
    parts = []
    try:
        for inner, stream in _text_streams(path):
            first = stream.readline()
            head = next(csv.reader([first]), None) if first else None
            if not head or not {"timestamp", "location-long", "location-lat"} <= {h.strip() for h in head}:
                info["skipped_inner"].append(f"{inner}: no timestamp/location columns")
                continue
            head = [h.strip() for h in head]
            use = [c for c in head if c in COLS]
            info["inner_files"].append(inner)
            info["columns_used"] = sorted(set(info["columns_used"]) | set(use))
            # the header line is already consumed, so pass the column names explicitly
            reader = pd.read_csv(stream, header=None, names=head, usecols=use, dtype=str, chunksize=400_000,
                                 on_bad_lines="skip", low_memory=False)
            for ch in reader:
                c = _clean_chunk(ch, study_key(folder), st)
                if len(c):
                    parts.append(c)
    except Exception as e:  # keep going; report the file
        info["status"] = f"error: {type(e).__name__}: {e}"[:300]
    if parts:
        df = pd.concat(parts, ignore_index=True)
        n = len(df)
        df = df.drop_duplicates(["bird_id", "_bin"]).drop(columns="_bin")  # bins split across chunks
        st["removed_thinning_3h"] += n - len(df)
        info["rows_out"] = len(df)
        info["species"] = df["species"].value_counts().to_dict()
        info["sensors"] = df["sensor"].value_counts().to_dict()
        info["n_birds"] = int(df["bird_id"].nunique())
        info["first_fix"], info["last_fix"] = str(df["timestamp"].min()), str(df["timestamp"].max())
        tmp = out.with_suffix(".tmp")
        df.to_csv(tmp, index=False, compression="gzip", date_format="%Y-%m-%d %H:%M:%S")
        tmp.replace(out)
    elif info["status"] == "ok":
        info["status"] = "no location rows"
        out.with_suffix(".empty").write_text(json.dumps({**info, **st}, default=str))
    info["rows_in"] = st["rows_read"]
    info.update(st)
    info["seconds"] = round(time.time() - t0, 1)
    return info


def stage_extract(workers: int) -> pd.DataFrame:
    EXTRACT.mkdir(parents=True, exist_ok=True)
    idx_path = CLEAN / "extract_index.csv"
    old = pd.read_csv(idx_path) if idx_path.exists() else pd.DataFrame()
    jobs = [(f, str(p)) for f, p in find_sources()]
    todo = []
    for f, p in jobs:
        out = EXTRACT / f"{study_key(f)}_{hashlib.md5(Path(p).name.encode()).hexdigest()[:8]}.csv.gz"
        if not out.exists() and not out.with_suffix(".empty").exists():
            todo.append((f, p))
    REPORT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(SKIPPED).to_csv(REPORT / "skipped_files.csv", index=False)
    log(f"stage 1: {len(jobs)} candidate data files ({sum(Path(p).stat().st_size for _, p in jobs) / 1e9:.2f} GB), "
        f"{len(SKIPPED)} files skipped by name/type (see clean/report/skipped_files.csv), {len(todo)} still to extract, "
        f"{len(jobs) - len(todo)} already done")
    event("extract_start", candidates=len(jobs), skipped=len(SKIPPED), todo=len(todo), workers=workers)
    rows = []
    if todo:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(extract_one, j): j for j in todo}
            for k, fu in enumerate(as_completed(futs), 1):
                info = fu.result()
                for key in ("species", "sensors", "inner_files", "columns_used", "skipped_inner"):
                    info[key] = json.dumps(info[key], ensure_ascii=False)
                rows.append(info)
                event("extract_file", **info)
                removed = info["rows_in"] - info["rows_out"]
                log(f"  [{k}/{len(todo)}] {info['status']:<10} {info['bytes'] / 1e6:8.1f} MB  read {info['rows_in']:>11,}  kept {info['rows_out']:>9,}"
                    f"  (hidden {info['removed_hidden_visible_false']:,}, flagged {info['removed_marked_outlier']:,}, argos {info['removed_argos_class_0_A_B_Z']:,},"
                    f" bad time/coords {info['removed_bad_timestamp'] + info['removed_bad_coordinates'] + info['removed_zero_zero']:,},"
                    f" thinned {info['removed_thinning_3h']:,})  {info['n_birds']} birds  {info['seconds']}s  {info['study_folder'][:40]}/{info['file'][:50]}")
                if k % 20 == 0:  # save progress so an interrupted run keeps its index
                    _save_index(old, rows, idx_path)
    idx = _save_index(old, rows, idx_path)
    # extracted files that are missing from the index (e.g. the run was killed mid-way): index them now
    known = set(idx["out"]) if len(idx) else set()
    lost = [p for p in EXTRACT.glob("*.csv.gz") if p.name not in known]
    if lost:
        log(f"  re-indexing {len(lost)} extracted files")
        src = {f"{study_key(f)}_{hashlib.md5(Path(pth).name.encode()).hexdigest()[:8]}.csv.gz": (f, Path(pth).name) for f, pth in jobs}
        for pth in lost:
            d = pd.read_csv(pth, usecols=["species", "sensor"], dtype=str)
            f, name = src.get(pth.name, ("unknown", pth.name))
            rows.append({"study_folder": f, "file": name, "out": pth.name, "rows_in": None, "rows_out": len(d),
                         "species": json.dumps(d["species"].value_counts().to_dict()),
                         "sensors": json.dumps(d["sensor"].value_counts().to_dict()), "status": "reindexed"})
        idx = _save_index(old, rows, idx_path)
    return idx


def _save_index(old: pd.DataFrame, rows: list, idx_path: Path) -> pd.DataFrame:
    new = pd.DataFrame(rows)
    idx = pd.concat([old, new], ignore_index=True) if len(old) else new
    if len(idx):
        idx = idx.drop_duplicates("out", keep="last")
        idx.to_csv(idx_path, index=False)
    return idx


# --------------------------------------------------------------------------- stage 2: partition
def stage_partition(idx: pd.DataFrame, force: bool = False) -> dict:
    BYSP.mkdir(parents=True, exist_ok=True)
    stamp = BYSP / "_done.json"
    have = sorted(p.name for p in EXTRACT.glob("*.csv.gz"))
    if stamp.exists() and not force and json.loads(stamp.read_text()).get("files") == have:
        log("stage 2: species partition up to date")
        return json.loads(stamp.read_text())["counts"]
    for p in BYSP.glob("*.csv.gz"):
        p.unlink()
    counts: dict[str, int] = {}
    log(f"stage 2: partitioning {len(have)} extracted files by species")
    for k, name in enumerate(have, 1):
        df = pd.read_csv(EXTRACT / name, dtype={"bird_id": str, "species": str, "sensor": str})
        for sp, g in df.groupby("species"):
            if not isinstance(sp, str) or not sp or sp.split(" ")[0] in NON_BIRD_GENERA:
                continue
            f = BYSP / f"{slug(sp)}.csv.gz"
            first = not f.exists()
            with gzip.open(f, "at", encoding="utf-8", newline="") as fh:  # appends a gzip member; pandas reads them all
                g.to_csv(fh, index=False, header=first)
            counts[sp] = counts.get(sp, 0) + len(g)
        if k % 25 == 0:
            log(f"  {k}/{len(have)} files")
    stamp.write_text(json.dumps({"files": have, "counts": counts}))
    REPORT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(sorted(counts.items(), key=lambda x: -x[1]), columns=["species", "fixes_after_extract"]).to_csv(REPORT / "species_fixes_after_extract.csv", index=False)
    log(f"stage 2 done: {len(counts)} taxa, {sum(counts.values()):,} fixes; largest: " +
        ", ".join(f"{k} {v:,}" for k, v in sorted(counts.items(), key=lambda x: -x[1])[:8]))
    event("partition_end", taxa=len(counts), fixes=sum(counts.values()))
    return counts


# --------------------------------------------------------------------------- stage 3: mine
def tier_params(df: pd.DataFrame):
    from flywaymap.config import Params
    d = df.sort_values(["bird_id", "timestamp"])
    gaps = d.groupby("bird_id")["timestamp"].diff().dt.total_seconds() / 3600
    med = float(gaps.median()) if gaps.notna().any() else 24.0
    sensors = d["sensor"].str.lower().value_counts(normalize=True)
    geo = float(sensors.filter(like="geolocator").sum())
    p = Params()
    if geo > 0.5 or med > 13:
        tier = "sparse"  # geolocators, daily fixes: positions uncertain by ~100+ km
        p.resample_hours, p.min_fixes_per_day = 12, 1
        p.stop_eps_km, p.stop_eps_hours, p.stop_min_points, p.stop_min_hours = 150, 96, 3, 48
        p.move_km_per_day, p.min_leg_km, p.max_pause_days = 150, 800, 30
        p.hotspot_eps_km, p.max_speed_kmh = 250, 200
        p.outlier_min_dev_km, p.route_cluster_km, p.coverage_radius_km = 300, 600, 400
    elif med > 4.5:
        tier = "medium"  # Argos / 6-12 h GPS
        p.resample_hours, p.min_fixes_per_day = 6, 2
        p.stop_eps_km, p.stop_min_points = 25, 3
        p.route_cluster_km = 500
    else:
        tier = "dense"
        p.route_cluster_km = 500  # tested on real storks, ospreys, geese, gulls: 150 km (synthetic default) splits real flyways into many 1-leg routes
        if len(df) > 2_500_000:  # very large species: halve the rows
            p.resample_hours = 6
            p.min_fixes_per_day = 2
            p.stop_min_points = 3
    return p, tier, med


def _unwrap_dateline(df: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    df = df.sort_values(["bird_id", "timestamp"]).reset_index(drop=True)
    jump = df.groupby("bird_id")["lon"].diff().abs() > 180
    if not jump.any():
        return df, False
    df["lon"] = df.groupby("bird_id")["lon"].transform(lambda s: np.rad2deg(np.unwrap(np.deg2rad(s.to_numpy()))))
    return df, True


def _wrap(lon):
    return ((np.asarray(lon, dtype=float) + 180) % 360) - 180


def mine_species(sp: str, studies: dict) -> dict:
    from flywaymap import export, pipeline
    f = BYSP / f"{slug(sp)}.csv.gz"
    df = pd.read_csv(f, dtype={"bird_id": str, "species": str, "sensor": str}, parse_dates=["timestamp"])
    df = df.dropna(subset=["timestamp", "lat", "lon"])
    n_raw = len(df)
    p, tier, med = tier_params(df)
    df, unwrapped = _unwrap_dateline(df)
    import contextlib
    from flywaymap import behavior, timing as timing_mod
    buf = io.StringIO()
    t0 = time.time()
    with contextlib.redirect_stdout(buf):  # keep FlywayMap's own step-by-step timing log
        res = pipeline.run(df[["bird_id", "species", "timestamp", "lat", "lon"]], p, species_names={sp: sp}, verbose=True)
    run_seconds = time.time() - t0
    payload = export.build_payload(res)
    fx = res["fixes"]
    daily = res["daily"]
    legs = res["legs"]

    # display tracks: 1 point per bird-day, at most 60 birds (most data first)
    dd = daily.copy()
    dd["day"] = (pd.to_datetime(dd["date"]) - pd.Timestamp("1970-01-01")).dt.days
    birds = dd["bird_id"].value_counts().index[:60]
    tracks = {}
    for b, g in dd[dd["bird_id"].isin(birds)].groupby("bird_id"):
        g = g.sort_values("day")
        if len(g) > 900:
            g = g.iloc[:: int(np.ceil(len(g) / 900))]
        tracks[b.split(":", 1)[1]] = [[int(a), round(float(la), 3), round(float(lo), 3)] for a, la, lo in zip(g["day"], g["lat"], g["lon"])]

    # month-by-month median latitude and seasonal areas
    dd["month"] = pd.to_datetime(dd["date"]).dt.month
    mlat = dd.groupby("month")["lat"].median().reindex(range(1, 13))
    summer = dd[dd["month"].isin([6, 7])]
    winter = dd[dd["month"].isin([12, 1])]
    area = lambda g: [round(float(g["lat"].median()), 2), round(float(_wrap(g["lon"].median())), 2)] if len(g) >= 5 else None

    for r in payload["routes"]:
        r["major"] = bool(r["n_legs"] >= 3 and r["n_birds"] >= 2)
    hot = payload["hotspots"]
    for h in hot:
        h["lon"] = round(float(_wrap(h["lon"])), 3)
    dev = res["deviation"]
    flagged = dev[dev["flag_route_deviation"]] if len(dev) else dev
    out = {
        "sci": sp, "tier": tier, "median_fix_interval_h": round(med, 1), "dateline_unwrapped": unwrapped,
        "n_birds": int(fx["bird_id"].nunique()), "n_fixes_raw_thinned": int(n_raw), "n_fixes_clean": int(len(fx)),
        "years": [int(fx["timestamp"].dt.year.min()), int(fx["timestamp"].dt.year.max())],
        "clean_report": {k: (int(v) if isinstance(v, (int, np.integer)) else v) for k, v in res["clean_report"].items() if not isinstance(v, dict)},
        "n_legs": int(len(legs)),
        "leg_median_km": round(float(legs["distance_km"].median()), 0) if len(legs) and "distance_km" in legs else None,
        "leg_median_days": round(float(legs["n_days"].median()), 1) if len(legs) and "n_days" in legs else None,
        "routes": payload["routes"], "hotspots": hot, "timing": payload["timing"],
        "route_quality": {k: {kk: round(vv, 3) for kk, vv in v.items()} for k, v in res["route_quality"].items()},
        "n_outlier_legs": int(len(flagged)), "n_stopovers": int((res["stops"]["kind"] == "stopover").sum()) if len(res["stops"]) else 0,
        "monthly_lat": [None if pd.isna(x) else round(float(x), 1) for x in mlat],
        "summer_area": area(summer), "winter_area": area(winter),
        "studies": studies.get(sp, []),
        "tracks": tracks,
    }
    occ = res["occurrence"]
    if len(occ):
        ncol = int(round(360 / p.cell_deg))
        occ = occ.assign(j=occ["j"].astype(int) % ncol)
        # coarse-tier species use their own cell size in the table; keep the global 0.5 degree grid
    summary = {
        "species": sp, "tier": tier, "birds": out["n_birds"], "fixes": out["n_fixes_clean"], "legs": out["n_legs"],
        "routes": len(out["routes"]), "hotspots": len(hot), "outlier_legs": out["n_outlier_legs"],
        "first_year": out["years"][0], "last_year": out["years"][1],
        "summer_lat": out["summer_area"][0] if out["summer_area"] else None,
        "winter_lat": out["winter_area"][0] if out["winter_area"] else None,
        "lat_range": round(float(mlat.max() - mlat.min()), 1) if mlat.notna().sum() > 1 else None,
    }
    legs_out = legs.assign(species=sp)
    hot_out = pd.DataFrame(hot).assign(species=sp) if hot else pd.DataFrame()

    # ---------------- everything else worth reporting
    st = res["stops"]
    states = res["states"]
    try:
        state_ari = round(float(behavior.agreement(states["kmeans"], states["gmm"])), 3)
    except Exception:
        state_ari = None
    cmp = timing_mod.compare_departures(legs, res["cp_phases"]) if len(legs) else {}
    dev = res["deviation"]
    routes_rows = [{"species": sp, **{k: v for k, v in r.items() if k != "coords"}, "start": r["coords"][0], "end": r["coords"][-1]} for r in payload["routes"]]
    outl = []
    if len(dev):
        for r in dev[dev["flag_route_deviation"]].itertuples():
            outl.append({"species": sp, "leg_id": r.leg_id, "bird_id": r.bird_id, "season": r.season,
                         "start_date": str(getattr(r, "start_date", ""))[:10], "deviation_km": round(float(r.deviation_km), 1),
                         "robust_z": round(float(r.robust_z), 2)})
    lof = res["lof"]
    details = {
        "species": sp, "tier": tier, "median_fix_interval_h": round(med, 2), "dateline_unwrapped": unwrapped,
        "params_used": p.to_dict(), "seconds_flywaymap": round(run_seconds, 1),
        "flywaymap_log": buf.getvalue().strip().splitlines(),
        "rows_from_extract": int(n_raw), "clean_report": res["clean_report"],
        "n_birds": out["n_birds"], "n_bird_days": int(len(daily)), "years": out["years"],
        "n_studies": len(out["studies"]), "studies": out["studies"],
        "legs_by_season": legs["season"].value_counts().to_dict() if len(legs) else {},
        "leg_km_median": out["leg_median_km"], "leg_days_median": out["leg_median_days"],
        "residence_pauses_inside_legs": int(len(res["pauses"])),
        "stopover_clusters_by_kind": st["kind"].value_counts().to_dict() if len(st) else {},
        "hotspots": len(hot), "hotspot_birds_max": max([h["n_birds"] for h in hot], default=0),
        "routes_total": len(payload["routes"]), "routes_major": sum(r["major"] for r in payload["routes"]),
        "route_quality": out["route_quality"],
        "timing": payload["timing"],
        "timing_rule_vs_pelt": cmp,
        "behaviour_states_kmeans": states["kmeans"].value_counts().to_dict(),
        "behaviour_states_gmm": states["gmm"].value_counts().to_dict(),
        "behaviour_kmeans_vs_gmm_ari": state_ari,
        "outlier_legs_route_deviation": outl,
        "lof_top5": [{"leg_id": legs.loc[i, "leg_id"], "lof": round(float(v), 2)} for i, v in lof.sort_values(ascending=False).head(5).items()] if len(lof.dropna()) else [],
        "nearme_rows": int(len(occ)),
        "summer_area": out["summer_area"], "winter_area": out["winter_area"], "monthly_median_lat": out["monthly_lat"],
        "display_birds": len(out["tracks"]),
    }
    timing_rows = [{"species": sp, **t, "monthly_share": json.dumps(t["monthly_share"])} for t in payload["timing"]]
    return {"json": out, "summary": summary, "occurrence": occ, "legs": legs_out, "hotspots": hot_out,
            "details": details, "routes_rows": routes_rows, "outliers": outl, "timing_rows": timing_rows}


def study_catalog(idx: pd.DataFrame) -> dict:
    """species -> list of {title, doi, rights, birds}"""
    man = {}
    for mf in ("manifest.json", "manifest_selected.json", "manifest_outside.json", "manifest_missed.json"):
        p = ROOT / "movebank_repo" / mf
        if p.exists():
            for o in json.loads(p.read_text(encoding="utf-8")):
                # Windows drops trailing dots from folder names, so compare without them
                man[re.sub(r"[^A-Za-z0-9._-]+", "_", o["title"])[:90].strip("_").rstrip("._")] = o
    extra = {"white_stork_argos": {"title": "MPIAB Argos white stork tracking 1991-2017", "doi": "doi:10.5441/001/1.k29d81dh", "rights": "CC0 1.0 Universal"},
             "lbbg_juvenile": {"title": "LBBG_JUVENILE (Zenodo 22083230)", "doi": "https://zenodo.org/records/22083230", "rights": "CC0 1.0 Universal"},
             "medgull_antwerpen": {"title": "MEDGULL_ANTWERPEN (Zenodo 12623583)", "doi": "https://zenodo.org/records/12623583", "rights": "CC0 1.0 Universal"}}
    cat: dict[str, dict] = {}
    for _, r in idx.iterrows():
        if not isinstance(r.get("species"), str):
            continue
        meta = man.get(str(r["study_folder"]).rstrip("._")) or extra.get(r["study_folder"]) or {"title": r["study_folder"], "doi": "", "rights": "see README"}
        for sp, n in json.loads(r["species"]).items():
            key = (meta.get("title"),)
            d = cat.setdefault(sp, {})
            e = d.setdefault(key, {"title": meta.get("title"), "doi": meta.get("doi", ""), "rights": meta.get("rights", ""), "fixes": 0})
            e["fixes"] += int(n)
    return {sp: sorted(v.values(), key=lambda e: -e["fixes"]) for sp, v in cat.items()}


def stage_mine(counts: dict, idx: pd.DataFrame, only: list[str] | None, min_fixes: int = 50) -> None:
    (SITE_DATA / "sp").mkdir(parents=True, exist_ok=True)
    studies = study_catalog(idx)
    names = sorted(s for s, n in counts.items() if n >= min_fixes)
    too_small = sorted(s for s, n in counts.items() if n < min_fixes)
    if only:
        names = [s for s in names if s in only]
    log(f"stage 3: mining {len(names)} species; {len(too_small)} species skipped with fewer than {min_fixes} fixes: {', '.join(too_small) or 'none'}")
    event("mine_start", species=len(names), too_small=too_small, min_fixes=min_fixes)
    (LOGS / "species").mkdir(parents=True, exist_ok=True)
    details_all, routes_all, outliers_all, timing_all = [], [], [], []
    if not only and (CLEAN / "mine_errors.log").exists():
        (CLEAN / "mine_errors.log").unlink()
    sums, occs, legs_all, hot_all, fails = [], [], [], [], {}
    cache_dir = CLEAN / "mined"
    cache_dir.mkdir(exist_ok=True)
    src_stamp = {s: (BYSP / f"{slug(s)}.csv.gz").stat().st_mtime for s in names}
    for k, sp in enumerate(names, 1):
        cj = cache_dir / f"{slug(sp)}.pkl"
        t0 = time.time()
        try:
            r = pd.read_pickle(cj) if (cj.exists() and not only and cj.stat().st_mtime > src_stamp[sp]) else None
            if r is not None and "details" in r:
                how = "cached"
            else:
                r = mine_species(sp, studies)
                pd.to_pickle(r, cj)
                how = "mined"
            (SITE_DATA / "sp" / f"{slug(sp)}.json").write_text(json.dumps(r["json"], separators=(",", ":")), encoding="utf-8")
            sums.append(r["summary"])
            if len(r["occurrence"]):
                occs.append(r["occurrence"])
            legs_all.append(r["legs"])
            if len(r["hotspots"]):
                hot_all.append(r["hotspots"])
            s = r["summary"]
            d = r["details"]
            details_all.append(d)
            routes_all += r["routes_rows"]
            outliers_all += r["outliers"]
            timing_all += r["timing_rows"]
            (LOGS / "species" / f"{slug(sp)}.json").write_text(json.dumps(d, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
            cr = d["clean_report"]
            log(f"  [{k}/{len(names)}] {how} {sp} [{d['tier']}, fix every ~{d['median_fix_interval_h']} h, {d['n_studies']} studies]: "
                f"{s['birds']} birds, {d['rows_from_extract']:,} fixes in -> {cr.get('n_output', 0):,} after cleaning "
                f"(speed spikes {cr.get('removed_speed_spikes', 0):,}, {cr.get('n_segments', 0):,} track segments), {d['n_bird_days']:,} bird-days | "
                f"legs {s['legs']} {d['legs_by_season']} | routes {d['routes_major']} main / {d['routes_total']} | hotspots {s['hotspots']} | "
                f"unusual legs {s['outlier_legs']} | rule vs PELT agree {d['timing_rule_vs_pelt'].get('matched_fraction', float('nan')):.2f} | "
                f"{time.time() - t0:.0f}s")
            event("species_done", how=how, **{k2: v for k2, v in d.items() if k2 not in ("flywaymap_log", "studies", "params_used", "monthly_median_lat")})
        except Exception as e:
            fails[sp] = f"{type(e).__name__}: {e}"
            log(f"  [{k}/{len(names)}] FAILED {sp}: {fails[sp]}")
            (CLEAN / "mine_errors.log").open("a", encoding="utf-8").write(f"--- {sp}\n{traceback.format_exc()}\n")
    if only:  # partial rerun: merge with the previous summary table
        prev = CLEAN / "gps_species_summary.csv"
        if prev.exists():
            old = pd.read_csv(prev)
            sums = old[~old["species"].isin([s["species"] for s in sums])].to_dict("records") + sums
    pd.DataFrame(sums).sort_values("species").to_csv(CLEAN / "gps_species_summary.csv", index=False)
    if not only:
        if legs_all:
            pd.concat(legs_all, ignore_index=True).to_csv(CLEAN / "gps_legs_all.csv", index=False)
        if hot_all:
            pd.concat(hot_all, ignore_index=True).drop(columns=["months"], errors="ignore").to_csv(CLEAN / "gps_hotspots_all.csv", index=False)
        if occs:
            pd.concat(occs, ignore_index=True).to_pickle(CLEAN / "gps_occurrence.pkl")
    (CLEAN / "mine_failures.json").write_text(json.dumps(fails, indent=1))
    REPORT.mkdir(parents=True, exist_ok=True)
    if not only:
        flat = []
        for d in details_all:
            row = {k: v for k, v in d.items() if not isinstance(v, (list, dict))}
            row.update({f"clean_{k}": v for k, v in d["clean_report"].items() if not isinstance(v, dict)})
            row.update({f"pelt_{k}": v for k, v in d["timing_rule_vs_pelt"].items()})
            row["legs_autumn"] = d["legs_by_season"].get("autumn", 0)
            row["legs_spring"] = d["legs_by_season"].get("spring", 0)
            row["stopover_clusters"] = d["stopover_clusters_by_kind"].get("stopover", 0)
            row["residence_clusters"] = d["stopover_clusters_by_kind"].get("residence", 0)
            row["outlier_legs"] = len(d["outlier_legs_route_deviation"])
            sil = d["route_quality"].get("silhouette", {})
            ari = d["route_quality"].get("ari_dtw_vs_frechet", {})
            row["route_silhouette_mean"] = round(float(np.mean(list(sil.values()))), 3) if sil else None
            row["route_ari_dtw_frechet_mean"] = round(float(np.mean(list(ari.values()))), 3) if ari else None
            row["licences"] = "; ".join(sorted({x["rights"] for x in d["studies"]}))
            flat.append(row)
        pd.DataFrame(flat).to_csv(REPORT / "species_mining.csv", index=False)
        pd.DataFrame(routes_all).to_csv(REPORT / "routes_all.csv", index=False)
        pd.DataFrame(outliers_all).to_csv(REPORT / "unusual_legs.csv", index=False)
        pd.DataFrame(timing_all).to_csv(REPORT / "timing_all.csv", index=False)
        q = [{"species": d["species"], "group": g, "silhouette": d["route_quality"].get("silhouette", {}).get(g),
              "ari_dtw_vs_frechet": v} for d in details_all for g, v in d["route_quality"].get("ari_dtw_vs_frechet", {}).items()]
        pd.DataFrame(q).to_csv(REPORT / "route_quality.csv", index=False)
    event("mine_end", mined=len(details_all), failed=fails)
    log(f"stage 3 done: {len(details_all)} species mined, {len(fails)} failed" + (f" ({', '.join(fails)})" if fails else ""))


# --------------------------------------------------------------------------- stage 3b: sightings for ALL species
def stage_sightings(skip: bool):
    if skip:
        log("stage 3b: sightings mining skipped (--skip-sightings)")
        return None
    sys.path.insert(0, str(ROOT / "pipeline"))
    import mine_gbif_cube
    log("stage 3b: mining GBIF sighting cubes (all species)")
    return mine_gbif_cube.run(log=log, event=event)


# --------------------------------------------------------------------------- stage 4: combine for the site
def gbif_lookup(names: list[str], offline: bool) -> dict:
    cache_p = CLEAN / "gbif_names.json"
    cache = json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else {}
    todo = [n for n in names if n not in cache]
    if todo and not offline:
        log(f"stage 4: looking up {len(todo)} names on GBIF")

        def get(url):
            req = urllib.request.Request(url, headers={"User-Agent": "flywaymap-student-project"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode())

        def one(n):
            try:
                m = get("https://api.gbif.org/v1/species/match?" + urllib.parse.urlencode({"name": n}))
                key = m.get("usageKey")
                common = ""
                if key:
                    v = get(f"https://api.gbif.org/v1/species/{key}/vernacularNames?limit=200")
                    en = [x["vernacularName"] for x in v.get("results", []) if x.get("language") == "eng"]
                    common = max(set(en), key=en.count) if en else ""
                return n, {"key": str(m.get("speciesKey") or key or ""), "class": m.get("class", ""), "family": m.get("family", ""), "common": common}
            except Exception:
                return n, None

        with ThreadPoolExecutor(6) as ex:
            for n, v in ex.map(one, todo):
                if v:
                    cache[n] = v
        cache_p.write_text(json.dumps(cache, indent=0), encoding="utf-8")
    return cache


def stage_combine(offline: bool) -> dict:
    from flywaymap import config
    SITE_DATA.mkdir(parents=True, exist_ok=True)
    gsum = pd.read_csv(CLEAN / "gps_species_summary.csv") if (CLEAN / "gps_species_summary.csv").exists() else pd.DataFrame(columns=["species"])
    top = pd.read_csv(ROOT / "top500_gbif" / "species_top500.csv", dtype={"speciesKey": str})
    cls = pd.read_csv(CLEAN / "species_classification.csv", dtype={"speciesKey": str}) if (CLEAN / "species_classification.csv").exists() else pd.DataFrame()
    mined = json.loads((CLEAN / "species_mined.json").read_text(encoding="utf-8")) if (CLEAN / "species_mined.json").exists() else {}
    names = gbif_lookup(sorted(set(gsum["species"]) - set(top["scientificName"])), offline)

    # drop taxa that GBIF says are not birds
    not_bird = {n for n, v in names.items() if v and v.get("class") and v["class"] != "Aves"}
    not_bird &= set(gsum["species"])
    no_name = sorted(n for n in set(gsum["species"]) - set(top["scientificName"]) if not (names.get(n) or {}).get("common"))
    log(f"stage 4: {len(gsum)} mined taxa; removed {len(not_bird)} non-bird taxa: {', '.join(sorted(not_bird)) or 'none'}")
    log(f"  {len(no_name)} GPS species have no English name from GBIF (shown by scientific name): {', '.join(no_name[:30])}{' ...' if len(no_name) > 30 else ''}")
    gsum = gsum[~gsum["species"].isin(not_bird)]

    species = []
    gps = {r["species"]: r for r in gsum.to_dict("records")}
    for r in top.to_dict("records"):
        m = mined.get(r["speciesKey"])
        g = gps.pop(r["scientificName"], None)
        species.append({"k": r["speciesKey"], "sci": r["scientificName"], "common": r["commonName"] or "", "family": r["family"] or "",
                        "cls": m["cls"] if m else "", "gbif": True, "gps": bool(g), "file": slug(r["scientificName"]) if g else "",
                        "birds": int(g["birds"]) if g else 0})
    for sp, g in sorted(gps.items()):
        v = names.get(sp) or {}
        species.append({"k": v.get("key") or sp, "sci": sp, "common": v.get("common", ""), "family": v.get("family", ""),
                        "cls": "", "gbif": False, "gps": True, "file": slug(sp), "birds": int(g["birds"])})
    # sightings-cube results (all species): flag + better class
    cube_dir = SITE_DATA / "gbif"
    cube_keys = {p.stem for p in cube_dir.glob("*.json")} if cube_dir.exists() else set()
    cube_cls = {}
    sm_p = REPORT / "sightings_mining.csv"
    if sm_p.exists() and cube_keys:
        t = pd.read_csv(sm_p, dtype={"speciesKey": str})
        cube_cls = dict(zip(t["speciesKey"], t["class"].fillna("")))
    for s_ in species:
        s_["cube"] = s_["k"] in cube_keys
        if s_["k"] in cube_cls and cube_cls[s_["k"]]:
            s_["cls_country"] = s_["cls"]
            s_["cls"] = cube_cls[s_["k"]]
    if cube_keys:
        log(f"  {sum(s_['cube'] for s_ in species)} of {len(species)} species have sightings-cube results")
    # GBIF monthly counts per country (as in the earlier site)
    cent = {}
    for r in csv.DictReader(open(ROOT / "site" / "centroids.csv", encoding="utf-8-sig")):
        cent[r["ISO"]] = [round(float(r["latitude"]), 2), round(float(r["longitude"]), 2), r["COUNTRY"]]
    cent.update({"HK": [22.3, 114.2, "Hong Kong"], "MO": [22.2, 113.55, "Macao"], "TW": [23.7, 121, "Taiwan"],
                 "XK": [42.6, 20.9, "Kosovo"], "AX": [60.2, 20, "Åland"], "EH": [24.5, -13, "Western Sahara"]})
    counts: dict = {}
    for r in csv.DictReader(open(ROOT / "top500_gbif" / "monthly_country_counts.csv", encoding="utf-8")):
        if r["country"] in cent:
            counts.setdefault(r["speciesKey"], {}).setdefault(r["country"], [0] * 12)[int(r["month"]) - 1] = int(r["count"])
    lat_curves = {k: v.get("lat") for k, v in mined.items()}
    (SITE_DATA / "gbif.json").write_text(json.dumps({"countries": cent, "counts": counts, "lat": lat_curves}, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    (SITE_DATA / "index.json").write_text(json.dumps({
        "built": time.strftime("%Y-%m-%d %H:%M"), "n_species": len(species), "n_gps": int(sum(s["gps"] for s in species)),
        "n_gps_birds": int(sum(s["birds"] for s in species)), "species": species}, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")

    # GPS near-me table in the FlywayMap format (read by web/nearme.js)
    occ_p = CLEAN / "gps_occurrence.pkl"
    if occ_p.exists():
        occ = pd.read_pickle(occ_p)
        occ = occ[~occ["species"].isin(not_bird)]
        sp_list = sorted(occ["species"].unique())
        common = {s["sci"]: s["common"] for s in species}
        p = config.Params()
        code = {"m": 0, "s": 1, "r": 2}
        sidx = {s: i for i, s in enumerate(sp_list)}
        rows = [[sidx[x.species], int(x.i), int(x.j), int(x.week), round(float(x.score), 3), code.get(x.phase, 0), int(x.n_birds), int(x.n_total)]
                for x in occ.itertuples()]
        (SITE_DATA / "nearme.json").write_text(json.dumps({
            "schema": 1, "species": [{"code": s, "name": common.get(s) or s} for s in sp_list],
            "params": {"cell_deg": p.cell_deg, "near_radius_cells": p.near_radius_cells, "week_radius": p.week_radius},
            "nearme_columns": ["species_idx", "i", "j", "week", "score", "phase", "n_birds", "n_total"], "nearme": rows},
            separators=(",", ":")), encoding="utf-8")
    n_gps = sum(s["gps"] for s in species)
    both = sum(1 for s in species if s["gps"] and s["gbif"])
    sizes = {p.relative_to(ROOT / "site").as_posix(): p.stat().st_size for p in SITE_DATA.rglob("*.json")}
    total_mb = sum(sizes.values()) / 1e6
    log(f"stage 4: site data written: {len(species)} species in the search ({n_gps} with GPS tracks, {both} with both GPS and GBIF, "
        f"{len(species) - n_gps} GBIF only); website data {total_mb:.1f} MB in {len(sizes)} files, largest "
        + ", ".join(f"{k} {v / 1e6:.1f} MB" for k, v in sorted(sizes.items(), key=lambda x: -x[1])[:5]))
    pd.DataFrame([{"file": k, "bytes": v} for k, v in sorted(sizes.items())]).to_csv(REPORT / "website_files.csv", index=False)
    info = {"species_in_site": len(species), "gps_species": n_gps, "cube_species": sum(s_.get("cube", False) for s_ in species), "gps_and_gbif": both, "gbif_only": len(species) - n_gps,
            "non_birds_removed": sorted(not_bird), "no_english_name": no_name, "website_mb": round(total_mb, 2),
            "website_files": len(sizes)}
    event("combine_end", **info)
    return info


# --------------------------------------------------------------------------- stage 5: report
def _fmt(v) -> str:
    if isinstance(v, (float, np.floating)):
        return "" if np.isnan(v) else (f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.3g}" if v != int(v) else f"{int(v)}")
    if isinstance(v, (int, np.integer)):
        return f"{v:,}"
    return str(v)


def _md_table(df: pd.DataFrame, max_rows: int = 40) -> str:
    if df is None or len(df) == 0:
        return "\n_none_\n\n"
    df = df.head(max_rows)
    cols = list(df.columns)
    out = "\n| " + " | ".join(str(c) for c in cols) + " |\n|" + "---|" * len(cols) + "\n"
    for r in df.itertuples(index=False):
        out += "| " + " | ".join(_fmt(v) for v in r) + " |\n"
    return out + "\n"


def stage_report(env: dict, stage_secs: dict, combine: dict, args: dict) -> None:
    """Write clean/BUILD_REPORT.md: every number needed for the project report, with pointers to the CSVs."""
    from flywaymap.config import Params
    REPORT.mkdir(parents=True, exist_ok=True)
    idx = pd.read_csv(CLEAN / "extract_index.csv") if (CLEAN / "extract_index.csv").exists() else pd.DataFrame()
    for c in FILTERS + ["bytes", "rows_out", "n_birds", "seconds"]:
        if c not in idx:
            idx[c] = 0
    idx[FILTERS + ["bytes", "rows_out", "n_birds", "seconds"]] = idx[FILTERS + ["bytes", "rows_out", "n_birds", "seconds"]].fillna(0)
    skipped = pd.read_csv(REPORT / "skipped_files.csv") if (REPORT / "skipped_files.csv").exists() and (REPORT / "skipped_files.csv").stat().st_size > 5 else pd.DataFrame(columns=["reason", "bytes"])
    sm = pd.read_csv(REPORT / "species_mining.csv") if (REPORT / "species_mining.csv").exists() else pd.DataFrame()
    if len(sm) and combine.get("non_birds_removed"):
        sm = sm[~sm["species"].isin(combine["non_birds_removed"])]
    fails = json.loads((CLEAN / "mine_failures.json").read_text()) if (CLEAN / "mine_failures.json").exists() else {}

    # studies table (one row per study folder)
    cat = study_catalog(idx)
    studies = {}
    for sp, lst in cat.items():
        for e in lst:
            d = studies.setdefault(e["title"], {"study": e["title"], "doi": e["doi"], "licence": e["rights"], "species": set(), "fixes_used": 0})
            d["species"].add(sp)
            d["fixes_used"] += e["fixes"]
    st_df = pd.DataFrame([{**v, "species": "; ".join(sorted(v["species"]))} for v in studies.values()]).sort_values("fixes_used", ascending=False) if studies else pd.DataFrame()
    st_df.to_csv(REPORT / "studies_used.csv", index=False)

    # cleaning funnel across all files
    tot = {c: int(idx[c].sum()) for c in FILTERS}
    kept = int(idx["rows_out"].sum())
    funnel = [{"step": c.replace("removed_", "removed: ").replace("_", " "), "rows": v,
               "share_of_read_%": round(100 * v / tot["rows_read"], 2) if tot["rows_read"] else None} for c, v in tot.items()]
    funnel.append({"step": "kept after extraction", "rows": kept, "share_of_read_%": round(100 * kept / tot["rows_read"], 2) if tot["rows_read"] else None})
    funnel_df = pd.DataFrame(funnel)
    funnel_df.to_csv(REPORT / "cleaning_funnel.csv", index=False)
    idx.to_csv(REPORT / "extract_files.csv", index=False)

    sensors: dict = {}
    for js in idx.get("sensors", pd.Series(dtype=str)).dropna():
        try:
            for k, v in json.loads(js).items():
                sensors[k] = sensors.get(k, 0) + int(v)
        except Exception:
            pass
    status = idx["status"].fillna("").str.split(":").str[0].value_counts().to_dict() if "status" in idx else {}
    errors = idx[idx["status"].fillna("").str.startswith("error")][["study_folder", "file", "status"]] if "status" in idx else pd.DataFrame()

    L = []
    w = L.append
    w(f"# FlywayMap build report\n\nRun `{env.get('run_id')}`, written {time.strftime('%Y-%m-%d %H:%M')}. "
      f"Generated automatically by `pipeline/build_all.py`; every number below comes from this run. Detailed tables are in `clean/report/`, "
      f"the full console log in `clean/logs/build_{env.get('run_id')}.log`, one JSON per species in `clean/logs/species/`, "
      f"and machine-readable events in `clean/logs/events.jsonl`.\n")
    w("## 1. Run\n")
    w(_md_table(pd.DataFrame([{"item": k, "value": v} for k, v in env.items()] + [{"item": "arguments", "value": json.dumps(args)}])))
    w("\nStage durations (minutes):\n\n" + _md_table(pd.DataFrame([{"stage": k, "minutes": round(v / 60, 1)} for k, v in stage_secs.items()])))
    w("\n## 2. Input data\n")
    w(f"- Candidate data files: **{len(idx):,}** ({idx['bytes'].sum() / 1e9:.2f} GB read in this or earlier runs).\n")
    w(f"- Files skipped by name or type: **{len(skipped):,}** ({skipped['bytes'].sum() / 1e9:.2f} GB), list in `skipped_files.csv`.\n")
    if len(skipped):
        w("\n" + _md_table(skipped.assign(reason=skipped["reason"].str.replace(r" \(.*\)", "", regex=True)).groupby("reason").agg(files=("reason", "size"), GB=("bytes", lambda x: round(x.sum() / 1e9, 2))).reset_index()))
    w(f"\n- Extraction status per file: {status}.\n")
    if len(errors):
        w("\nFiles that failed to read:\n\n" + _md_table(errors))
    w(f"\n- Studies contributing location data: **{len(st_df):,}**; licences: " +
      (", ".join(f"{k}: {v}" for k, v in st_df['licence'].value_counts().items()) if len(st_df) else "n/a") + " (`studies_used.csv`).\n")
    w(f"- Sensor types of kept fixes: " + ", ".join(f"{k}: {v:,}" for k, v in sorted(sensors.items(), key=lambda x: -x[1])) + ".\n")
    w("\n## 3. Cleaning funnel (extraction stage)\n\nFilters are applied in this order; each row counts fixes removed by that filter only. "
      f"Thinning keeps the first fix per bird per {THIN_HOURS} h bin.\n\n")
    w(_md_table(funnel_df, 50))
    if len(sm):
        w("\nSecond cleaning inside FlywayMap (per species, after extraction): speed spikes > max_speed_kmh with both neighbours too fast, "
          "gap segmentation, thinning to the tier's interval.\n\n")
        cols = [c for c in ["clean_n_input", "clean_removed_speed_spikes", "clean_removed_duplicates", "clean_n_output", "clean_n_segments"] if c in sm]
        w(_md_table(pd.DataFrame([{"measure": c.replace("clean_", ""), "total": int(sm[c].fillna(0).sum())} for c in cols])))
    w("\n## 4. Species\n")
    w(f"- Taxa found in the data: see `species_fixes_after_extract.csv`. Mined: **{len(sm)}** bird species; failed: **{len(fails)}**"
      + (f" ({', '.join(fails)})" if fails else "") + f"; non-bird taxa removed: {', '.join(combine.get('non_birds_removed', [])) or 'none'}.\n")
    w(f"- Website search: **{combine.get('species_in_site', 0)}** species ({combine.get('gps_species', 0)} with GPS tracks, "
      f"{combine.get('gps_and_gbif', 0)} with both GPS and GBIF sightings, {combine.get('gbif_only', 0)} GBIF only).\n")
    if len(sm):
        w("\nData-quality tiers (choose the mining settings, see section 6):\n\n" + _md_table(sm.groupby("tier").agg(species=("species", "size"), birds=("n_birds", "sum")).reset_index()))
        legs = int(sm.get("legs_autumn", 0).sum() + sm.get("legs_spring", 0).sum())
        w(f"\n## 5. Mining results (all species)\n\n")
        tot5 = [("tagged birds", int(sm["n_birds"].sum())), ("bird-days", int(sm["n_bird_days"].sum())),
                ("migration legs", legs), ("  autumn legs", int(sm.get("legs_autumn", pd.Series(dtype=int)).sum())), ("  spring legs", int(sm.get("legs_spring", pd.Series(dtype=int)).sum())),
                ("routes (all)", int(sm["routes_total"].sum())), ("routes (main: >= 3 legs from >= 2 birds)", int(sm["routes_major"].sum())),
                ("ST-DBSCAN stopover clusters", int(sm.get("stopover_clusters", pd.Series(dtype=int)).sum())), ("stopover hotspots (>= 2 birds)", int(sm["hotspots"].sum())),
                ("unusual legs (route deviation)", int(sm.get("outlier_legs", pd.Series(dtype=int)).sum())),
                ("species with >= 1 migration leg", int(((sm.get("legs_autumn", 0) + sm.get("legs_spring", 0)) > 0).sum()))]
        w(_md_table(pd.DataFrame(tot5, columns=["measure", "value"])))
        for col, label in (("route_silhouette_mean", "route silhouette (species mean)"), ("route_ari_dtw_frechet_mean", "ARI DTW vs Frechet clustering"),
                           ("pelt_matched_fraction", "share of legs whose start matches a PELT change point within 3 days"),
                           ("pelt_median_abs_error_days", "median |rule - PELT| departure difference (days)"),
                           ("behaviour_kmeans_vs_gmm_ari", "behaviour states: ARI k-means vs GMM")):
            if col in sm and sm[col].notna().any():
                w(f"- {label}: median {sm[col].median():.2f} across {int(sm[col].notna().sum())} species (min {sm[col].min():.2f}, max {sm[col].max():.2f})\n")
        show = [c for c in ["species", "tier", "n_studies", "n_birds", "n_bird_days", "legs_autumn", "legs_spring", "routes_major", "routes_total",
                            "hotspots", "outlier_legs", "pelt_matched_fraction", "first_year", "years"] if c in sm]
        w("\nTop 40 species by number of tagged birds (full table: `species_mining.csv`):\n\n" + _md_table(sm.sort_values("n_birds", ascending=False)[show], 40))
        tm = pd.read_csv(REPORT / "timing_all.csv") if (REPORT / "timing_all.csv").exists() and (REPORT / "timing_all.csv").stat().st_size > 5 else pd.DataFrame()
        if len(tm):
            tm = tm.sort_values("n_legs", ascending=False)
            for c in ("dep_doy_median", "dep_doy_q25", "dep_doy_q75", "arr_doy_median"):
                tm[c.replace("doy", "date")] = tm[c].map(lambda d: (pd.Timestamp("2021-01-01") + pd.Timedelta(days=float(d) - 1)).strftime("%b %d") if pd.notna(d) else "")
            w("\nMigration timing, 30 best-sampled species-seasons (`timing_all.csv`):\n\n" +
              _md_table(tm[["species", "season", "n_legs", "dep_date_q25", "dep_date_median", "dep_date_q75", "arr_date_median", "median_days"]], 30))
    cls_p = CLEAN / "species_classification.csv"
    if cls_p.exists():
        cl = pd.read_csv(cls_p)
        w("\n## 5b. GBIF sightings part (from pipeline/mine_gbif.py, reused by this build)\n\n"
          f"- Species with monthly country counts: {len(pd.read_csv(ROOT / 'top500_gbif' / 'species_top500.csv'))}; classified: {len(cl)}.\n")
        w(_md_table(cl["class"].value_counts().rename_axis("class").reset_index(name="species")))
        both = [sp for sp in sm["species"]] if len(sm) else []
        if both and "scientificName" in cl:
            j = cl[cl["scientificName"].isin(both)][["scientificName", "commonName", "class", "seasonality", "lat_amp"]]
            j = j.merge(sm[["species", "n_birds", "legs_autumn", "legs_spring"]], left_on="scientificName", right_on="species").drop(columns="species")
            w("Species with both GPS tracks and a GBIF migrant class (cross-check of the two methods):\n" + _md_table(j.sort_values("n_birds", ascending=False), 60))
    sm_meta = (combine or {}).get("sightings")
    if sm_meta:
        w("\n## 5c. Sightings mining for all species (GBIF SQL cubes, `pipeline/mine_gbif_cube.py`)\n\n")
        w(_md_table(pd.DataFrame([{"item": k, "value": json.dumps(v, default=str) if isinstance(v, (dict, list)) else v}
                                  for k, v in sm_meta.items() if k != "gbif_requests"])))
        req = sm_meta.get("gbif_requests") or {}
        if req:
            w("GBIF downloads (cite these DOIs):\n" + _md_table(pd.DataFrame([{"cube": n, **{k: r.get(k) for k in ("key", "doi", "submitted", "totalRecords")}} for n, r in req.items()])))
        st_ = pd.read_csv(REPORT / "sightings_mining.csv") if (REPORT / "sightings_mining.csv").exists() else pd.DataFrame()
        if len(st_):
            w("Strongest migrants by north-south span of the population path (full table `sightings_mining.csv`, per region `sightings_regions.csv`):\n" +
              _md_table(st_.sort_values("lat_amp", ascending=False)[["commonName", "scientificName", "class", "lat_amp", "seasonality", "regions", "summer_timing", "winter_timing"]], 30))
        vs = REPORT / "sightings_vs_gps.csv"
        if vs.exists():
            w("Cross-check with GPS-tagged species (`sightings_vs_gps.csv`):\n" + _md_table(pd.read_csv(vs), 60))
    p = Params()
    w("\n## 6. Settings used\n\n")
    w(f"- Extraction: Movebank `visible=false` and manually/algorithm/import-marked outliers removed; Argos location classes {sorted(BAD_ARGOS_LC)} removed; "
      f"fixes at (0, 0), outside valid ranges or without time, animal id or species removed; thinned to 1 fix per bird per {THIN_HOURS} h.\n")
    w("- Tier rule: geolocator share > 50 % or median gap > 13 h -> sparse; median gap > 4.5 h -> medium; else dense. "
      "Dense species with > 2.5 M fixes are thinned to 6 h.\n")
    tiers = []
    for t, chg in (("dense", {"route_cluster_km": 500}),
                   ("medium", {"resample_hours": 6, "min_fixes_per_day": 2, "stop_eps_km": 25, "stop_min_points": 3, "route_cluster_km": 500}),
                   ("sparse", {"resample_hours": 12, "min_fixes_per_day": 1, "stop_eps_km": 150, "stop_eps_hours": 96, "stop_min_points": 3,
                               "stop_min_hours": 48, "move_km_per_day": 150, "min_leg_km": 800, "max_pause_days": 30, "hotspot_eps_km": 250,
                               "max_speed_kmh": 200, "outlier_min_dev_km": 300, "route_cluster_km": 600, "coverage_radius_km": 400})):
        tiers.append({"tier": t, "changes from FlywayMap defaults": ", ".join(f"{k}={v} (default {getattr(p, k)})" for k, v in chg.items())})
    w(_md_table(pd.DataFrame(tiers)))
    w(f"\nAll other parameters are FlywayMap defaults: " + ", ".join(f"{k}={v}" for k, v in p.to_dict().items()) +
      ". The exact parameters used for each species are in `clean/logs/species/<species>.json` (`params_used`).\n")
    w("\n## 7. Known limitations (state these in the report)\n\n"
      "- Tracks are thinned, so stops shorter than the tier interval are invisible; sparse-tier (geolocator) positions have errors of 100+ km.\n"
      "- Season is named from the direction of travel (south = autumn for northern breeders), which is wrong for east-west or trans-equatorial patterns.\n"
      "- Route clusters depend on the cut (500/600 km); at most 120 legs per species-season are clustered, the rest are assigned to the nearest route.\n"
      "- 'Birds near you' scores are the share of a species' tagged birds present in a 0.5 degree cell-week, not a probability of seeing the bird; "
      "tagged birds are not a random sample of the population.\n"
      "- Studies differ in tag type, years and region; species-level results mix populations.\n"
      "- No ground truth for real data: quality is shown through agreement between methods (rule vs PELT, DTW vs Frechet, k-means vs GMM).\n")
    w("\n## 8. Output files\n\n" + _md_table(pd.DataFrame([
        ("clean/report/extract_files.csv", "every data file: size, rows read, rows removed per filter, rows kept, birds, species, sensors, time"),
        ("clean/report/skipped_files.csv", "files not read and why"),
        ("clean/report/cleaning_funnel.csv", "totals per cleaning filter"),
        ("clean/report/studies_used.csv", "every study used: title, DOI, licence, species, fixes"),
        ("clean/report/species_fixes_after_extract.csv", "fixes per taxon before mining"),
        ("clean/report/species_mining.csv", "one row per species: tier, birds, legs, routes, hotspots, quality metrics, licences"),
        ("clean/report/timing_all.csv", "departure/arrival windows per species and season"),
        ("clean/report/routes_all.csv", "every route: legs, birds, length, corridor, timing, start/end"),
        ("clean/report/route_quality.csv", "silhouette and DTW-vs-Frechet ARI per species-season"),
        ("clean/report/unusual_legs.csv", "legs flagged as unusual (route deviation)"),
        ("clean/report/website_files.csv", "size of every website data file"),
        ("clean/gps_legs_all.csv, clean/gps_hotspots_all.csv", "all legs and all hotspots"),
        ("clean/logs/species/*.json", "everything about one species, including FlywayMap's own step log"),
        ("clean/logs/build_<run>.log, clean/logs/events.jsonl", "full console log and structured events of every run"),
    ], columns=["file", "contents"]), 30))
    (CLEAN / "BUILD_REPORT.md").write_text("".join(L), encoding="utf-8")
    log(f"report written: clean/BUILD_REPORT.md (+ tables in clean/report/)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--species", action="append", help="only (re)mine these species")
    ap.add_argument("--offline", action="store_true", help="no GBIF name lookups")
    ap.add_argument("--skip-extract", action="store_true")
    ap.add_argument("--skip-sightings", action="store_true", help="do not mine the GBIF sighting cubes")
    a = ap.parse_args(argv)
    env = start_logging(sys.argv[1:] if argv is None else argv)
    t0 = time.time()
    secs = {}
    try:
        t = time.time()
        idx = pd.read_csv(CLEAN / "extract_index.csv") if a.skip_extract else stage_extract(a.workers)
        secs["1 extract"] = time.time() - t
        t = time.time()
        counts = stage_partition(idx)
        secs["2 partition"] = time.time() - t
        t = time.time()
        stage_mine(counts, idx, a.species)
        secs["3 mine"] = time.time() - t
        t = time.time()
        sight = stage_sightings(a.skip_sightings)
        secs["3b sightings"] = time.time() - t
        t = time.time()
        info = stage_combine(a.offline)
        info["sightings"] = (sight or {}).get("meta")
        secs["4 combine"] = time.time() - t
        secs["total"] = time.time() - t0
        stage_report(env, secs, info, vars(a))
    except Exception:
        log("BUILD FAILED:\n" + traceback.format_exc())
        event("run_failed", error=traceback.format_exc())
        raise
    event("run_end", minutes=round((time.time() - t0) / 60, 2), stage_seconds=secs)
    log(f"done in {(time.time() - t0) / 60:.1f} min. Report: clean/BUILD_REPORT.md. Start the site with site/start.bat")
    return 0


if __name__ == "__main__":
    sys.exit(main())
