# Contributing

1. `pip install -e ".[dev]"` then `python -m pytest -q` (about 1.5 minutes; the first test builds the synthetic data set).
2. Any change to `nearme.query` must be mirrored in `web/nearme.js`; `tests/test_export_web.py::test_js_python_parity` enforces it.
3. A new method needs (a) a function with a docstring that states its parameters, (b) a test that recovers planted truth
   from `flywaymap.synthetic` or a unit test.
4. Never commit raw GPS data.
5. Be honest in docs about what was not tested against live services.
