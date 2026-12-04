"""Small geodesy helpers (spherical earth; fine for tracks of a few thousand km).

Limitation: tracks that cross the antimeridian (longitude +/-180) are not
handled specially by the polyline helpers. Split such tracks first.
"""
from __future__ import annotations

import numpy as np

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km. Accepts scalars or arrays (broadcasting)."""
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(v, dtype=float)) for v in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def bearing_deg(lat1, lon1, lat2, lon2):
    """Initial bearing from point 1 to point 2, degrees clockwise from north (0-360)."""
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(v, dtype=float)) for v in (lat1, lon1, lat2, lon2))
    dlon = lon2 - lon1
    x = np.sin(dlon) * np.cos(lat2)
    y = np.cos(lat1) * np.sin(lat2) - np.sin(lat1) * np.cos(lat2) * np.cos(dlon)
    return (np.degrees(np.arctan2(x, y)) + 360.0) % 360.0


def to_xy_km(lat, lon, lat0=None, lon0=None):
    """Equirectangular projection to km around (lat0, lon0). Good to ~1% within ~1000 km."""
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    lat0 = float(np.nanmean(lat)) if lat0 is None else lat0
    lon0 = float(np.nanmean(lon)) if lon0 is None else lon0
    dlon = (lon - lon0 + 180.0) % 360.0 - 180.0
    x = EARTH_RADIUS_KM * np.radians(dlon) * np.cos(np.radians(lat0))
    y = EARTH_RADIUS_KM * np.radians(lat - lat0)
    return x, y


def path_length_km(lat, lon) -> float:
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    if len(lat) < 2:
        return 0.0
    return float(np.sum(haversine_km(lat[:-1], lon[:-1], lat[1:], lon[1:])))


def resample_polyline(lat, lon, n: int):
    """Resample a polyline to ``n`` points equally spaced along its length."""
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    if len(lat) == 1:
        return np.full(n, lat[0]), np.full(n, lon[0])
    seg = haversine_km(lat[:-1], lon[:-1], lat[1:], lon[1:])
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    if cum[-1] == 0:
        return np.full(n, lat[0]), np.full(n, lon[0])
    target = np.linspace(0.0, cum[-1], n)
    return np.interp(target, cum, lat), np.interp(target, cum, lon)


def point_to_polyline_km(lat, lon, poly_lat, poly_lon):
    """Shortest distance (km) from each point to a polyline."""
    lat = np.atleast_1d(np.asarray(lat, dtype=float))
    lon = np.atleast_1d(np.asarray(lon, dtype=float))
    poly_lat = np.asarray(poly_lat, dtype=float)
    poly_lon = np.asarray(poly_lon, dtype=float)
    lat0, lon0 = float(np.mean(poly_lat)), float(np.mean(poly_lon))
    px, py = to_xy_km(lat, lon, lat0, lon0)
    ax, ay = to_xy_km(poly_lat, poly_lon, lat0, lon0)
    if len(ax) == 1:
        return np.hypot(px - ax[0], py - ay[0])
    bx, by = ax[1:], ay[1:]
    ax, ay = ax[:-1], ay[:-1]
    dx, dy = bx - ax, by - ay
    seg_len2 = np.maximum(dx * dx + dy * dy, 1e-12)
    t = ((px[:, None] - ax[None, :]) * dx[None, :] + (py[:, None] - ay[None, :]) * dy[None, :]) / seg_len2[None, :]
    t = np.clip(t, 0.0, 1.0)
    cx = ax[None, :] + t * dx[None, :]
    cy = ay[None, :] + t * dy[None, :]
    return np.min(np.hypot(px[:, None] - cx, py[:, None] - cy), axis=1)


def cell_ij(lat, lon, deg: float):
    """Integer grid cell indices for a ``deg`` x ``deg`` global grid."""
    i = np.floor((np.asarray(lat, dtype=float) + 90.0) / deg).astype(int)
    j = np.floor((np.asarray(lon, dtype=float) + 180.0) / deg).astype(int)
    return i, j


def cell_key(i, j):
    """String key used in the web data files, e.g. ``"285_193"``."""
    if np.ndim(i) == 0:
        return f"{int(i)}_{int(j)}"
    return np.array([f"{a}_{b}" for a, b in zip(i, j)])


def cell_center(i, j, deg: float):
    return (i + 0.5) * deg - 90.0, (j + 0.5) * deg - 180.0


def week_of_year(dates) -> np.ndarray:
    """Week number 1-52 (day-of-year // 7 + 1, capped at 52)."""
    doy = np.asarray(dates.dt.dayofyear if hasattr(dates, "dt") else dates.dayofyear)
    return np.minimum((doy - 1) // 7 + 1, 52)
