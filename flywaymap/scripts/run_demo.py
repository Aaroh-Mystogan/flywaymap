#!/usr/bin/env python
"""Convenience wrapper: python scripts/run_demo.py  ==  python -m flywaymap demo"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from flywaymap.cli import main  # noqa: E402

raise SystemExit(main(["demo", *sys.argv[1:]]))
