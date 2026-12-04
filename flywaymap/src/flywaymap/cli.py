"""Command line: ``python -m flywaymap demo|run|evaluate``."""
from __future__ import annotations

import argparse
import json
import sys

from . import evaluate as ev, export, io_movebank, pipeline, synthetic
from .config import Params


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="flywaymap", description="Mine GPS bird tracks for routes, stopovers and timing.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help="run on synthetic data with planted truth and write web/data")
    d.add_argument("--out-web", default="web/data")
    d.add_argument("--out-tables", default="data/processed")
    d.add_argument("--birds", type=int, default=10)
    r = sub.add_parser("run", help="run on Movebank CSV exports")
    r.add_argument("csv", nargs="+")
    r.add_argument("--species", action="append", default=[], help="species name per CSV, in order")
    r.add_argument("--params", help="params JSON (see data/processed/params.json after a run)")
    r.add_argument("--out-web", default="web/data")
    r.add_argument("--out-tables", default="data/processed")
    a = ap.parse_args(argv)

    if a.cmd == "demo":
        p = Params()
        tracks, truth = synthetic.make_dataset(p, n_birds=a.birds)
        res = pipeline.run(tracks, p, weather_df=truth["weather"], species_names=truth["species"], verbose=True)
        print(json.dumps(ev.evaluate(res, truth), indent=2, default=str))
    else:
        import pandas as pd
        p = Params.from_json(a.params) if a.params else Params()
        parts = [io_movebank.read_csv(f, a.species[i] if i < len(a.species) else None) for i, f in enumerate(a.csv)]
        res = pipeline.run(pd.concat(parts, ignore_index=True), p, verbose=True)
    print("wrote", export.write_web_data(res, a.out_web))
    export.write_tables(res, a.out_tables)
    return 0


if __name__ == "__main__":
    sys.exit(main())
