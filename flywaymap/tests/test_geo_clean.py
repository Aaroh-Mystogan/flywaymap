import numpy as np
import pandas as pd
import pytest

from flywaymap import clean, geo
from flywaymap.config import Params


def test_haversine_known_distance():
    # Berlin -> Paris is about 878 km
    assert geo.haversine_km(52.52, 13.405, 48.857, 2.352) == pytest.approx(878, abs=5)


def test_cell_and_week():
    i, j = geo.cell_ij(0.1, 0.1, 0.5)
    assert (int(i), int(j)) == (180, 360)
    assert geo.week_of_year(pd.Series(pd.to_datetime(["2021-01-01", "2021-12-31"]))).tolist() == [1, 52]


def test_params_roundtrip(tmp_path):
    p = Params(stop_eps_km=20)
    f = tmp_path / "p.json"
    p.to_json(str(f))
    assert Params.from_json(str(f)).stop_eps_km == 20


def test_standardize_requires_columns():
    with pytest.raises(ValueError):
        clean.standardize(pd.DataFrame({"bird_id": [1]}))


def test_speed_spike_removed_and_duplicates():
    t = pd.date_range("2021-05-01", periods=50, freq="h")
    df = pd.DataFrame({"bird_id": "A", "species": "x", "timestamp": t, "lat": 50.0 + np.arange(50) * 0.001, "lon": 10.0})
    df.loc[25, ["lat", "lon"]] = [10.0, 80.0]          # impossible jump and back
    df = pd.concat([df, df.iloc[[3]]])                  # duplicate row
    out, rep = clean.clean_tracks(df, Params())
    assert rep["removed_speed_spikes"] >= 1 and rep["removed_duplicates"] >= 1
    assert out["lat"].between(49, 51).all()
