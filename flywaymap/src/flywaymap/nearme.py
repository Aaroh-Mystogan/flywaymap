"""'Which migratory birds might I see around me?'

Builds a table of presence scores per species x grid cell x week of year from GPS
tracks (and optionally from sightings) and answers point-and-date queries.

The score for a cell-week is the fraction of the species' tracked birds that were
there: ``n_birds_present / n_birds_total``. Sightings add an independent score and
the two are combined with a noisy-OR: ``1 - (1 - s_gps) * (1 - s_sight)``.
The web app (web/app.js) re-implements :func:`query` and must stay identical;
tests/test_web_parity.py checks that.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import Params
from .geo import cell_ij, cell_key, week_of_year

PHASE_CODE = {"migration": "m", "stopover": "s", "resident": "r"}
PHASE_TEXT = {"m": "passing through on migration", "s": "resting at a stopover", "r": "staying (breeding or wintering area)"}


def _empty_occurrence() -> pd.DataFrame:
    return pd.DataFrame(columns=["species", "i", "j", "week", "n_birds", "phase", "n_total", "score_gps", "score_sight", "score"])


def occurrence_table(daily: pd.DataFrame, p: Params | None = None) -> pd.DataFrame:
    """Presence per species x cell x week from the daily table (needs ``phase``)."""
    p = p or Params()
    if daily.empty:  # e.g. too few fixes per day for a daily table: no presence data
        return _empty_occurrence()
    d = daily.copy()
    d["i"], d["j"] = cell_ij(d["lat"], d["lon"], p.cell_deg)
    d["week"] = week_of_year(d["date"])
    totals = d.groupby("species")["bird_id"].nunique().rename("n_total")
    rows = []
    for (sp, i, j, w), g in d.groupby(["species", "i", "j", "week"], sort=True):
        counts = g["phase"].map(PHASE_CODE).value_counts()
        # deterministic tie-break: migration > stopover > resident
        top = max(counts.items(), key=lambda kv: (kv[1], {"m": 2, "s": 1, "r": 0}[kv[0]]))[0]
        rows.append({"species": sp, "i": int(i), "j": int(j), "week": int(w), "n_birds": int(g["bird_id"].nunique()), "phase": top})
    if not rows:
        return _empty_occurrence()
    t = pd.DataFrame(rows).merge(totals, left_on="species", right_index=True)
    t["score_gps"] = t["n_birds"] / t["n_total"]
    t["score_sight"] = 0.0
    t["score"] = t["score_gps"]
    return t


def sightings_scores(sightings: pd.DataFrame, p: Params | None = None) -> pd.DataFrame:
    """Score from sightings (columns: species, lat, lon, date; optional checklist_id).

    With ``checklist_id``: reporting frequency = checklists with the species /
    all checklists in the cell-week (effort-corrected). Without it: a presence
    index ``min(1, records / 10)`` that is NOT a frequency.
    """
    p = p or Params()
    s = sightings.copy()
    s["date"] = pd.to_datetime(s["date"])
    s["i"], s["j"] = cell_ij(s["lat"], s["lon"], p.cell_deg)
    s["week"] = week_of_year(s["date"])
    if "checklist_id" in s.columns:
        eff = s.groupby(["i", "j", "week"])["checklist_id"].nunique().rename("effort")
        sp = s.groupby(["species", "i", "j", "week"])["checklist_id"].nunique().rename("n").reset_index()
        sp = sp.merge(eff.reset_index(), on=["i", "j", "week"])
        sp["score_sight"] = (sp["n"] / sp["effort"]).clip(0, 1)
    else:
        sp = s.groupby(["species", "i", "j", "week"]).size().rename("n").reset_index()
        sp["score_sight"] = (sp["n"] / 10.0).clip(0, 1)
    return sp[["species", "i", "j", "week", "score_sight"]]


def combine(gps: pd.DataFrame, sight: pd.DataFrame | None) -> pd.DataFrame:
    """Merge GPS and sightings scores with a noisy-OR."""
    if sight is None or sight.empty:
        return gps
    m = gps.drop(columns=["score_sight", "score"]).merge(sight, on=["species", "i", "j", "week"], how="outer")
    m["score_gps"] = m["score_gps"].fillna(0.0)
    m["score_sight"] = m["score_sight"].fillna(0.0)
    m["score"] = 1 - (1 - m["score_gps"]) * (1 - m["score_sight"])
    m["phase"] = m["phase"].fillna("m")
    m["n_birds"] = m["n_birds"].fillna(0).astype(int)
    m["n_total"] = m["n_total"].fillna(0).astype(int)
    return m


def _wrap_week(w: int) -> int:
    return (w - 1) % 52 + 1


def query(table: pd.DataFrame, species_names: dict, lat: float, lon: float, when, p: Params | None = None, top_k: int = 10) -> list[dict]:
    """Species likely around (lat, lon) in the week of ``when``.

    Every table row within ``near_radius_cells`` cells and ``week_radius`` weeks
    contributes ``score * 0.7**(cell steps) * 0.85**(week steps)``; the best
    contribution per species is its final score.
    """
    p = p or Params()
    ci, cj = (int(v) for v in cell_ij(lat, lon, p.cell_deg))
    w0 = int(week_of_year(pd.Series([pd.Timestamp(when)]))[0])
    best: dict[str, dict] = {}
    idx = table.set_index(["i", "j", "week"]).sort_index() if not table.empty else table
    for di in range(-p.near_radius_cells, p.near_radius_cells + 1):
        for dj in range(-p.near_radius_cells, p.near_radius_cells + 1):
            for dw in range(-p.week_radius, p.week_radius + 1):
                key = (ci + di, cj + dj, _wrap_week(w0 + dw))
                if key not in idx.index:
                    continue
                rows = idx.loc[[key]]
                for _, r in rows.iterrows():
                    cs, ws = max(abs(di), abs(dj)), abs(dw)
                    val = float(r["score"]) * (0.7 ** cs) * (0.85 ** ws)
                    cur = best.get(r["species"])
                    if cur is None or val > cur["score"] + 1e-12:
                        best[r["species"]] = {
                            "species": r["species"], "score": val, "phase": r["phase"], "n_birds": int(r["n_birds"]),
                            "n_total": int(r["n_total"]), "week": int(key[2]),
                        }
    out = sorted(best.values(), key=lambda r: (-r["score"], r["species"]))[:top_k]
    for r in out:
        name = species_names.get(r["species"], r["species"])
        r["common"] = name
        r["score"] = round(r["score"], 4)
        r["reason"] = f"{r['n_birds']} of {r['n_total']} tracked {name} were {PHASE_TEXT.get(r['phase'], 'here')} here around week {r['week']}"
    return out


def precision_at_k(daily: pd.DataFrame, p: Params | None = None, k: int = 3, max_queries: int = 400, seed: int = 0) -> dict:
    """Leave-one-bird-out check: build the table without a bird, then ask whether
    that bird's species is in the top-k at the bird's own (cell, week) positions."""
    p = p or Params()
    rng = np.random.default_rng(seed)
    hits, n = 0, 0
    for bird in daily["bird_id"].unique():
        train = daily[daily["bird_id"] != bird]
        held = daily[daily["bird_id"] == bird]
        table = occurrence_table(train, p)
        names = {s: s for s in table["species"].unique()}
        sample = held.iloc[rng.permutation(len(held))[: max(1, max_queries // daily["bird_id"].nunique())]]
        for _, r in sample.iterrows():
            top = {x["species"] for x in query(table, names, r["lat"], r["lon"], r["date"], p, top_k=k)}
            hits += int(r["species"] in top)
            n += 1
    return {"k": k, "n_queries": n, "precision_at_k": hits / max(n, 1)}
