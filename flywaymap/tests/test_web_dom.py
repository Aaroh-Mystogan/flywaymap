"""Drive the real page in headless Chromium with a stubbed Leaflet (no tiles, no network)."""
import functools
import http.server
import pathlib
import threading

import pytest

pw = pytest.importorskip("playwright.sync_api")
ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def server(result, tmp_path_factory):
    from flywaymap import export
    web = tmp_path_factory.mktemp("web")
    for f in ("index.html", "app.js", "nearme.js", "style.css"):
        (web / f).write_bytes((ROOT / "web" / f).read_bytes())
    export.write_web_data(result, web / "data")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(web))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/index.html"
    srv.shutdown()


def test_page_draws_routes_and_nearme(server):
    stub = (ROOT / "tests/leaflet_stub.js").read_text()
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/leaflet.js", lambda r: r.fulfill(body=stub, content_type="application/javascript"))
        page.route("**/leaflet.css", lambda r: r.fulfill(body="", content_type="text/css"))
        page.goto(server)
        page.wait_for_function("window.__leaflet.polylines.length > 0")
        assert page.eval_on_selector("#timing", "e => e.innerText").count("\n") >= 1
        page.fill("#date", "2021-04-10")
        page.evaluate("window.__leaflet.clicks({latlng: {lat: 46.8, lng: 20.5}})")
        page.wait_for_selector("#nearme li")
        text = page.inner_text("#nearme")
        assert "Demo Stork" in text and "Demo Crane" in text
        page.fill("#search", "Demo Osprey (synthetic)")
        page.dispatch_event("#search", "change")
        n = page.evaluate("window.__leaflet.polylines.length")
        assert n >= 3 and not errors
        b.close()
