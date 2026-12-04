"""Guards added when running on the real Movebank data."""
import pandas as pd

from flywaymap import outliers, routes
from flywaymap.config import Params


def test_route_deviation_with_no_routes(result):
    out = outliers.route_deviation(result["legs"].iloc[0:0], {}, {}, pd.DataFrame(), Params())
    assert out.empty and "flag_route_deviation" in out


def test_route_cap_assigns_every_leg(result):
    p = Params(route_max_legs=8)
    legs, rt, geoms, _ = routes.build_routes(result["legs"].drop(columns="route_id"), result["polylines"], p)
    assert legs["route_id"].notna().all()
    assert rt["n_legs"].sum() == len(legs)
