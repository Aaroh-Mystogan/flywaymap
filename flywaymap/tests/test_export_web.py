import json
import pathlib
import shutil
import subprocess

import numpy as np
import pytest

from flywaymap import export, nearme

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_export_has_no_raw_fixes(result, tmp_path):
    p = export.write_web_data(result, tmp_path)
    j = json.loads(p.read_text())
    assert {"routes", "hotspots", "timing", "nearme"} <= set(j)
    assert "timestamp" not in p.read_text()
    assert len(j["routes"]) == len(result["routes"])


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_python_parity(result, params, tmp_path):
    """The JavaScript near-me query must return the same species and scores as Python."""
    p = export.write_web_data(result, tmp_path)
    rng = np.random.default_rng(1)
    d = result["daily"]
    pts = d.iloc[rng.permutation(len(d))[:150]]
    qs = [(float(r.lat) + rng.normal(0, 0.3), float(r.lon) + rng.normal(0, 0.3), str(r.date.date())) for r in pts.itertuples()]
    (tmp_path / "q.json").write_text(json.dumps(qs))
    script = (f"const N=require({json.dumps(str(ROOT / 'web/nearme.js'))});const d=require({json.dumps(str(p))});"
              f"const q=require({json.dumps(str(tmp_path / 'q.json'))});const i=N.buildIndex(d);"
              "console.log(JSON.stringify(q.map(x=>{const [y,m,dd]=x[2].split('-').map(Number);return N.query(d,i,x[0],x[1],y,m,dd,10).map(r=>[r.species,r.score,r.reason]);})));")
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    for (lat, lon, date), js in zip(qs, out):
        py = nearme.query(result["occurrence"], result["species_names"], lat, lon, date, params, top_k=10)
        assert [r["species"] for r in py] == [r[0] for r in js]
        assert [r["score"] for r in py] == pytest.approx([r[1] for r in js], abs=1e-9)
        assert [r["reason"] for r in py] == [r[2] for r in js]
