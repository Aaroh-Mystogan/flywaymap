"""The synthetic data has planted truth; the pipeline must recover it."""
from flywaymap import evaluate, nearme


def test_stopovers_recovered(result, dataset):
    s = evaluate.stopover_recovery(dataset[1]["stopovers"], result["hotspots"])
    assert s["recall"] == 1.0 and s["median_km"] < 30
    assert s["precision"] >= 0.9  # no flood of overnight roosts


def test_departure_dates(result, dataset):
    d = evaluate.departure_error(dataset[1]["departures"], result["legs"])
    assert d["n_matched"] == d["n_truth"] and d["within_3_days"] >= 0.95


def test_detour_flagged_without_false_positives(result, dataset):
    d = evaluate.detour_flagged(dataset[1]["detour"], result["deviation"])
    assert d["detour_flagged"] and d["false_positives"] == 0


def test_routes_one_per_species_season(result):
    r = result["routes"]
    assert set(r["species"]) == {"demo_stork", "demo_crane", "demo_osprey"}
    assert (r["length_km"] > 1000).all()


def test_weather_tailwind_dominates(result):
    m = result["weather"]["model"]
    assert m["auc"] > 0.8 and max(m["importance"], key=m["importance"].get) == "tailwind"


def test_nearme_leave_one_bird_out(result, params):
    assert nearme.precision_at_k(result["daily"], params, k=3, max_queries=120)["precision_at_k"] > 0.9


def test_nearme_query_at_shared_stopover(result, params):
    # stork and crane share stop A at (46.8, 20.5) in spring
    out = nearme.query(result["occurrence"], result["species_names"], 46.8, 20.5, "2021-04-10", params, top_k=5)
    assert {"demo_stork", "demo_crane"} <= {o["species"] for o in out}


def test_clean_report_consistent(result):
    c = result["clean_report"]
    assert c["n_input"] - c["n_output"] == sum(v for k, v in c.items() if k.startswith("removed_"))
