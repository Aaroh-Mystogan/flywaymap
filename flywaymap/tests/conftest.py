import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from flywaymap import pipeline, synthetic  # noqa: E402
from flywaymap.config import Params  # noqa: E402


@pytest.fixture(scope="session")
def params():
    return Params()


@pytest.fixture(scope="session")
def dataset(params):
    return synthetic.make_dataset(params)


@pytest.fixture(scope="session")
def result(dataset, params):
    tracks, truth = dataset
    return pipeline.run(tracks, params, weather_df=truth["weather"], species_names=truth["species"])
