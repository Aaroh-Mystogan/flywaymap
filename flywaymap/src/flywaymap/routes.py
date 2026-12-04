"""Route extraction: resample legs, compare them with DTW / Frechet distance,
cluster hierarchically, and average each cluster into a route with a corridor."""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform
from sklearn.metrics import adjusted_rand_score, silhouette_score

from .config import Params
from .geo import haversine_km, point_to_polyline_km, resample_polyline


def leg_polylines(daily: pd.DataFrame, legs: pd.DataFrame, p: Params | None = None) -> dict:
    """Map leg_id -> (lat[n], lon[n]): the daily centroids of the leg (starting
    the day before the first travel day), resampled to ``route_points`` points."""
    p = p or Params()
    out = {}
    for _, leg in legs.iterrows():
        g = daily[(daily["bird_id"] == leg["bird_id"]) & (daily["date"] >= leg["start_date"] - pd.Timedelta(days=1)) & (daily["date"] <= leg["end_date"])]
        if len(g) < 2:
            continue
        out[leg["leg_id"]] = resample_polyline(g["lat"].to_numpy(), g["lon"].to_numpy(), p.route_points)
    return out


def _pair_costs(a, b):
    return haversine_km(a[0][:, None], a[1][:, None], b[0][None, :], b[1][None, :])


def dtw_km(a, b) -> float:
    """Dynamic time warping distance between two resampled legs, as mean km per
    matched point pair along the optimal warping path."""
    c = _pair_costs(a, b)
    n, m = c.shape
    acc = np.full((n + 1, m + 1), np.inf)
    steps = np.zeros((n + 1, m + 1))
    acc[0, 0] = 0.0
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            prev = min((acc[i - 1, j - 1], 0), (acc[i - 1, j], 1), (acc[i, j - 1], 2))
            k = [(i - 1, j - 1), (i - 1, j), (i, j - 1)][prev[1]]
            acc[i, j] = c[i - 1, j - 1] + prev[0]
            steps[i, j] = steps[k] + 1
    return float(acc[n, m] / steps[n, m])


def frechet_km(a, b) -> float:
    """Discrete Frechet distance (km) between two resampled legs."""
    c = _pair_costs(a, b)
    n, m = c.shape
    ca = np.full((n, m), np.inf)
    ca[0, 0] = c[0, 0]
    for i in range(1, n):
        ca[i, 0] = max(ca[i - 1, 0], c[i, 0])
    for j in range(1, m):
        ca[0, j] = max(ca[0, j - 1], c[0, j])
    for i in range(1, n):
        for j in range(1, m):
            ca[i, j] = max(min(ca[i - 1, j], ca[i - 1, j - 1], ca[i, j - 1]), c[i, j])
    return float(ca[n - 1, m - 1])


def distance_matrix(ids, polylines, measure: str = "dtw") -> np.ndarray:
    fn = {"dtw": dtw_km, "frechet": frechet_km}[measure]
    n = len(ids)
    d = np.zeros((n, n))
    for i in range(n):
        for j in range(i + 1, n):
            d[i, j] = d[j, i] = fn(polylines[ids[i]], polylines[ids[j]])
    return d


def cluster_legs(dist: np.ndarray, cut_km: float) -> np.ndarray:
    """Average-linkage hierarchical clustering cut at ``cut_km``. Labels start at 0."""
    if len(dist) == 1:
        return np.array([0])
    z = linkage(squareform(dist, checks=False), method="average")
    return fcluster(z, t=cut_km, criterion="distance") - 1


def build_routes(legs: pd.DataFrame, polylines: dict, p: Params | None = None, measure: str = "dtw"):
    """Cluster legs per (species, season) and average each cluster.

    Returns ``(legs_with_route_id, routes_table, route_geoms, quality)`` where
    ``route_geoms[route_id] = (lat_array, lon_array)`` and ``quality`` holds the
    silhouette score per group and the ARI between DTW and Frechet clusterings.
    """
    p = p or Params()
    legs = legs[legs["leg_id"].isin(polylines)].copy()
    legs["route_id"] = None
    rows, geoms, quality = [], {}, {"silhouette": {}, "ari_dtw_vs_frechet": {}}
    for (sp, season), g in legs.groupby(["species", "season"]):
        all_ids = list(g["leg_id"])
        cap = getattr(p, "route_max_legs", 0) or len(all_ids)
        if len(all_ids) > cap:  # deterministic sample keeps the O(n^2) distance matrix affordable
            ids = list(g.sample(cap, random_state=p.seed)["leg_id"])
        else:
            ids = all_ids
        rest = [i for i in all_ids if i not in set(ids)]
        d = distance_matrix(ids, polylines, measure)
        labels = cluster_legs(d, p.route_cluster_km)
        if 1 < len(set(labels)) < len(ids):
            quality["silhouette"][f"{sp}|{season}"] = float(silhouette_score(d, labels, metric="precomputed"))
        other = "frechet" if measure == "dtw" else "dtw"
        d2 = distance_matrix(ids, polylines, other)
        quality["ari_dtw_vs_frechet"][f"{sp}|{season}"] = float(adjusted_rand_score(labels, cluster_legs(d2, p.route_cluster_km * (2.0 if other == "frechet" else 0.5))))
        if rest:  # assign unsampled legs to the closest cluster mean
            fn = {"dtw": dtw_km, "frechet": frechet_km}[measure]
            labs = sorted(set(labels))
            means = {lab: (np.mean([polylines[ids[i]][0] for i in np.flatnonzero(labels == lab)], axis=0),
                           np.mean([polylines[ids[i]][1] for i in np.flatnonzero(labels == lab)], axis=0)) for lab in labs}
            extra = [min(labs, key=lambda lab: fn(polylines[x], means[lab])) for x in rest]
            ids = ids + rest
            labels = np.concatenate([labels, np.array(extra, dtype=labels.dtype)])
        for lab in sorted(set(labels)):
            members = [ids[i] for i in np.flatnonzero(labels == lab)]
            rid = f"{sp}-{season}-R{int(lab) + 1}"
            legs.loc[legs["leg_id"].isin(members), "route_id"] = rid
            mean_lat = np.mean([polylines[m][0] for m in members], axis=0)
            mean_lon = np.mean([polylines[m][1] for m in members], axis=0)
            geoms[rid] = (mean_lat, mean_lon)
            allp_lat = np.concatenate([polylines[m][0] for m in members])
            allp_lon = np.concatenate([polylines[m][1] for m in members])
            corridor = float(np.percentile(point_to_polyline_km(allp_lat, allp_lon, mean_lat, mean_lon), 90))
            mg = g[g["leg_id"].isin(members)]
            rows.append({
                "route_id": rid, "species": sp, "season": season, "n_legs": len(members), "n_birds": int(mg["bird_id"].nunique()),
                "dep_doy_median": float(mg["start_date"].dt.dayofyear.median()), "arr_doy_median": float(mg["end_date"].dt.dayofyear.median()),
                "length_km": float(np.sum(haversine_km(mean_lat[:-1], mean_lon[:-1], mean_lat[1:], mean_lon[1:]))),
                "corridor_km": corridor,
            })
    return legs, pd.DataFrame(rows), geoms, quality


def leave_one_bird_out_coverage(legs: pd.DataFrame, polylines: dict, p: Params | None = None) -> dict:
    """For each bird: build routes from all OTHER birds (same species and season),
    pick the route closest to the held-out leg, and measure which share of the
    held-out leg's points lies within ``coverage_radius_km`` of that route."""
    p = p or Params()
    legs = legs[legs["leg_id"].isin(polylines)]
    cover = []
    for (sp, season), g in legs.groupby(["species", "season"]):
        ids = list(g["leg_id"])
        birds = g["bird_id"].to_numpy()
        d = distance_matrix(ids, polylines, "dtw")
        for bird in np.unique(birds):
            tr = np.flatnonzero(birds != bird)
            te = np.flatnonzero(birds == bird)
            if len(tr) == 0:
                continue
            labels = cluster_legs(d[np.ix_(tr, tr)], p.route_cluster_km)
            means = []
            for lab in sorted(set(labels)):
                mem = [ids[tr[k]] for k in np.flatnonzero(labels == lab)]
                means.append((np.mean([polylines[m][0] for m in mem], axis=0), np.mean([polylines[m][1] for m in mem], axis=0)))
            for k in te:
                lat, lon = polylines[ids[k]]
                dists = [point_to_polyline_km(lat, lon, ml, mo) for ml, mo in means]
                best = min(dists, key=lambda x: x.mean())
                cover.append(float(np.mean(best <= p.coverage_radius_km)))
    return {"n_legs": len(cover), "mean_coverage": float(np.mean(cover)) if cover else float("nan"), "radius_km": p.coverage_radius_km}
