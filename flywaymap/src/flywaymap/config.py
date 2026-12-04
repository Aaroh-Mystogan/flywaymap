"""All tunable parameters in one place.

Every default below is a starting point that works for hourly-to-3-hourly GPS
tracks of large, strongly migratory birds (storks, raptors, geese, cranes).
Change them with ``Params(move_km_per_day=100)`` or load a JSON file with
``Params.from_json(path)``. Choose each value to suit the species and tag type.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields


@dataclass
class Params:
    # --- cleaning -----------------------------------------------------------
    max_speed_kmh: float = 150.0  # fixes implying a higher speed are spikes
    gap_hours: float = 72.0  # a longer silence splits a track into segments
    resample_hours: float = 3.0  # keep one fix per bin of this length
    min_fixes_per_day: int = 3  # days with fewer fixes are ignored

    # --- migration legs (daily movement) ------------------------------------
    move_km_per_day: float = 50.0  # centroid shift that counts as a travel day
    max_pause_days: float = 20.0  # longest pause allowed inside one leg
    min_leg_km: float = 300.0  # shorter net displacement is not migration
    northern_breeder: bool = True  # southbound leg = autumn, northbound = spring

    # --- stopovers (ST-DBSCAN) ----------------------------------------------
    stop_eps_km: float = 15.0  # spatial neighbourhood radius
    stop_eps_hours: float = 24.0  # temporal neighbourhood radius
    stop_min_points: int = 4  # DBSCAN min_samples
    stop_min_hours: float = 12.0  # shorter clusters are not stopovers
    stop_max_days: float = 30.0  # longer clusters are breeding/wintering stays
    hotspot_eps_km: float = 60.0  # merge stopovers of different birds
    hotspot_min_birds: int = 2  # a hotspot needs this many different birds
    route_max_legs: int = 120  # cluster at most this many legs per species-season; the rest join the nearest route
    hotspot_min_median_days: float = 1.0  # median stay; drops overnight roosts along the route

    # --- routes -------------------------------------------------------------
    route_points: int = 25  # every leg is resampled to this many points
    route_cluster_km: float = 150.0  # cut height of the dendrogram (mean km)
    coverage_radius_km: float = 150.0  # "inside the corridor" for held-out birds

    # --- outliers -----------------------------------------------------------
    outlier_min_dev_km: float = 100.0  # ignore deviations smaller than this
    outlier_mad_k: float = 3.0  # robust z-score cut

    # --- changepoints -------------------------------------------------------
    cp_penalty_scale: float = 1.0  # penalty = scale * move_km_per_day**2

    # --- near-me grid -------------------------------------------------------
    cell_deg: float = 0.5  # side of one grid cell in degrees
    near_radius_cells: int = 1  # 1 = the 3 x 3 block around the user
    week_radius: int = 1  # +/- weeks around the query date

    # --- reproducibility ----------------------------------------------------
    seed: int = 42

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2)

    @classmethod
    def from_json(cls, path: str) -> "Params":
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        known = {f.name for f in fields(cls)}
        unknown = set(raw) - known
        if unknown:
            raise ValueError(f"Unknown parameter(s): {sorted(unknown)}")
        return cls(**raw)
