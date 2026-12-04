"""Behavioural states from step length and turning angle.

Three states, named by their mean speed: ``rest``, ``local`` (foraging / short
moves) and ``travel`` (fast, directed). Methods: k-means and Gaussian mixture
(always available) and a Gaussian HMM (needs the optional ``hmmlearn`` package).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score
from sklearn.mixture import GaussianMixture

STATE_NAMES = ["rest", "local", "travel"]


def _features(df: pd.DataFrame):
    ok = df["speed_kmh"].notna()
    turn = df["turn_deg"].fillna(90.0).to_numpy()  # unknown direction counts as "random"
    x = np.column_stack([np.log1p(df["speed_kmh"].fillna(0.0).to_numpy()), np.cos(np.radians(turn))])
    return x, ok.to_numpy()


def _name_states(raw: np.ndarray, speed: np.ndarray, ok: np.ndarray) -> np.ndarray:
    ks = sorted(set(raw[ok]))
    order = sorted(ks, key=lambda k: np.nanmean(speed[ok & (raw == k)]))
    names = {k: STATE_NAMES[min(i, 2)] for i, k in enumerate(order)}
    out = np.array([names.get(k, "unknown") for k in raw], dtype=object)
    out[~ok] = "unknown"
    return out


def fit_states(df: pd.DataFrame, method: str = "kmeans", n_states: int = 3, seed: int = 42) -> pd.Series:
    """Label every fix with a state. ``df`` must have speed_kmh and turn_deg
    (see :func:`flywaymap.features.add_step_features`)."""
    x, ok = _features(df)
    if ok.sum() < n_states * 5:
        return pd.Series("unknown", index=df.index)
    mu, sd = x[ok].mean(0), x[ok].std(0) + 1e-9
    z = (x - mu) / sd
    if method == "kmeans":
        raw = KMeans(n_states, n_init=10, random_state=seed).fit(z[ok]).predict(z)
    elif method == "gmm":
        raw = GaussianMixture(n_states, covariance_type="full", random_state=seed, n_init=3).fit(z[ok]).predict(z)
    elif method == "hmm":
        try:
            from hmmlearn.hmm import GaussianHMM  # optional dependency
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise ImportError("method='hmm' needs the optional package hmmlearn: pip install hmmlearn") from exc
        model = GaussianHMM(n_components=n_states, covariance_type="full", n_iter=100, random_state=seed)
        model.fit(z[ok])
        raw = model.predict(z)
    else:
        raise ValueError("method must be 'kmeans', 'gmm' or 'hmm'")
    return pd.Series(_name_states(raw, df["speed_kmh"].to_numpy(), ok), index=df.index)


def agreement(a: pd.Series, b: pd.Series) -> float:
    """Adjusted Rand index between two state labelings (1 = identical partitions)."""
    m = (a != "unknown") & (b != "unknown")
    return float(adjusted_rand_score(a[m], b[m])) if m.any() else float("nan")
