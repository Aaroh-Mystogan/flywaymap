"""Unusual journeys: legs that leave their route cluster, plus LOF on leg features."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.neighbors import LocalOutlierFactor

from .config import Params
from .geo import point_to_polyline_km


def route_deviation(legs: pd.DataFrame, polylines: dict, geoms: dict, routes: pd.DataFrame, p: Params | None = None) -> pd.DataFrame:
    """Mean distance (km) of each leg to the nearest MAJOR route of its (species,
    season) group, with a robust z-score within the group.

    A route is major if it holds at least ``max(3, 20 %)`` of the group's legs, so a
    detour that formed a cluster of its own is still compared with the usual
    route. A leg is flagged if its deviation exceeds
    ``median + outlier_mad_k * 1.4826 * MAD`` AND ``outlier_min_dev_km``."""
    p = p or Params()
    d = legs[legs["leg_id"].isin(polylines) & legs["route_id"].notna()].copy()
    major = {}
    if routes is None or routes.empty:
        d["deviation_km"] = np.nan
        d["robust_z"] = np.nan
        d["flag_route_deviation"] = False
        return d
    for (sp, season), g in routes.groupby(["species", "season"]):
        total = g["n_legs"].sum()
        ids = list(g[g["n_legs"] >= max(3, 0.2 * total)]["route_id"]) or [g.sort_values("n_legs").iloc[-1]["route_id"]]
        major[(sp, season)] = ids
    devs = []
    for r in d.itertuples():
        cands = major.get((r.species, r.season), [r.route_id])
        devs.append(min(float(np.mean(point_to_polyline_km(*polylines[r.leg_id], *geoms[c]))) for c in cands))
    d["deviation_km"] = devs
    d["robust_z"] = np.nan
    d["flag_route_deviation"] = False
    for _, g in d.groupby(["species", "season"]):
        med = g["deviation_km"].median()
        mad = 1.4826 * float(np.median(np.abs(g["deviation_km"] - med))) + 1e-6
        z = (g["deviation_km"] - med) / mad
        d.loc[g.index, "robust_z"] = z
        d.loc[g.index, "flag_route_deviation"] = (z > p.outlier_mad_k) & (g["deviation_km"] > p.outlier_min_dev_km)
    return d


def lof_legs(legs: pd.DataFrame, n_neighbors: int = 10) -> pd.Series:
    """Local Outlier Factor on leg shape features; larger = more unusual."""
    if len(legs) < 4:
        return pd.Series(np.nan, index=legs.index)
    x = legs[["distance_km", "n_days", "net_km", "pause_days"]].to_numpy(dtype=float)
    x = (x - x.mean(0)) / (x.std(0) + 1e-9)
    lof = LocalOutlierFactor(n_neighbors=min(n_neighbors, len(legs) - 1))
    lof.fit(x)
    return pd.Series(-lof.negative_outlier_factor_, index=legs.index)
