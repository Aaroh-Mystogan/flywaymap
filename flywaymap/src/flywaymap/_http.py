"""Tiny HTTP helper on the standard library, so the core needs no extra dependency.
Tests replace ``fetch`` with a mock; nothing here is run against live servers in CI."""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "flywaymap/0.1 (student research project)"


def fetch(url: str, params: dict | None = None, headers: dict | None = None, auth: tuple[str, str] | None = None,
          retries: int = 3, timeout: float = 60.0) -> bytes:
    """GET with simple retry and back-off on 429/5xx."""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    h = {"User-Agent": USER_AGENT, **(headers or {})}
    if auth:
        h["Authorization"] = "Basic " + base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise
    raise RuntimeError("unreachable")


def fetch_json(url: str, **kw):
    return json.loads(fetch(url, **kw).decode("utf-8"))
