"""Request the GBIF sighting cubes that let us mine ALL species (not only the GPS-tagged ones).

Two GBIF SQL downloads (free GBIF.org account needed; GBIF calls this service experimental):
  1. species cube: sightings per species x month x 1-degree cell, for the top-500 species + every GPS species
  2. effort cube:  ALL bird sightings per month x 1-degree cell (to correct for where birdwatchers are)

Option A (no password in any script): print the SQL and paste it at https://www.gbif.org/occurrence/download/sql
    python pipeline/gbif_cube.py --print-sql
  Save the two zip files GBIF emails you into  top500_gbif/cube/  (names do not matter).

Option B (the script submits, waits and downloads; asks for your GBIF username/password, never stores them):
    python pipeline/gbif_cube.py --submit

Docs: https://techdocs.gbif.org/en/data-use/api-sql-downloads
"""
from __future__ import annotations

import argparse
import base64
import getpass
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CUBE = ROOT / "top500_gbif" / "cube"
API = "https://api.gbif.org/v1/occurrence/download"
MIN_YEAR = 2010

FILTERS = f"""occurrenceStatus = 'PRESENT'
  AND hasCoordinate = TRUE
  AND hasGeospatialIssues = FALSE
  AND basisOfRecord = 'HUMAN_OBSERVATION'
  AND "year" >= {MIN_YEAR}
  AND "month" IS NOT NULL
  AND (coordinateUncertaintyInMeters IS NULL OR coordinateUncertaintyInMeters <= 20000)"""


def species_keys() -> list[int]:
    keys = set(pd.read_csv(ROOT / "top500_gbif" / "species_top500.csv", dtype={"speciesKey": str})["speciesKey"].astype(int))
    names = ROOT / "clean" / "gbif_names.json"
    if names.exists():  # GPS species outside the top 500 (filled by build_all.py stage 4)
        for v in json.loads(names.read_text(encoding="utf-8")).values():
            if v and v.get("class") == "Aves" and str(v.get("key", "")).isdigit():
                keys.add(int(v["key"]))
    return sorted(keys)


def sql_species(keys: list[int]) -> str:
    return (f"""SELECT speciesKey, "month", FLOOR(decimalLatitude) AS lat1, FLOOR(decimalLongitude) AS lon1, COUNT(*) AS n
FROM occurrence
WHERE speciesKey IN ({", ".join(map(str, keys))})
  AND {FILTERS}
GROUP BY speciesKey, "month", FLOOR(decimalLatitude), FLOOR(decimalLongitude)""")


def sql_effort() -> str:
    return (f"""SELECT "month", FLOOR(decimalLatitude) AS lat1, FLOOR(decimalLongitude) AS lon1, COUNT(*) AS n_all, COUNT(DISTINCT speciesKey) AS n_species
FROM occurrence
WHERE classKey = 212
  AND {FILTERS}
GROUP BY "month", FLOOR(decimalLatitude), FLOOR(decimalLongitude)""")


def _req(url: str, data: bytes | None = None, auth: tuple[str, str] | None = None, method: str | None = None):
    h = {"Content-Type": "application/json", "User-Agent": "flywaymap-student-project"}
    if auth:
        h["Authorization"] = "Basic " + base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    r = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(r, timeout=120) as resp:
        return resp.read()


def submit(sql: str, auth, email_me: bool = True) -> str:
    body = json.dumps({"sendNotification": email_me, "format": "SQL_TSV_ZIP", "sql": sql}).encode()
    try:
        return _req(API + "/request", body, auth, "POST").decode().strip().splitlines()[-1]
    except urllib.error.HTTPError as e:
        raise SystemExit(f"GBIF refused the request ({e.code}): {e.read().decode(errors='replace')[:800]}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--print-sql", action="store_true", help="print the two queries to paste on gbif.org")
    ap.add_argument("--submit", action="store_true", help="submit both, wait, download into top500_gbif/cube/")
    ap.add_argument("--check", nargs="*", help="check / download already submitted keys (from top500_gbif/cube/requests.json)")
    a = ap.parse_args(argv)
    CUBE.mkdir(parents=True, exist_ok=True)
    keys = species_keys()
    queries = {"species": sql_species(keys), "effort": sql_effort()}
    for name, q in queries.items():
        (CUBE / f"query_{name}.sql").write_text(q, encoding="utf-8")
    print(f"{len(keys)} species keys. Queries saved to {CUBE / 'query_species.sql'} and {CUBE / 'query_effort.sql'}")
    if a.print_sql or not (a.submit or a.check is not None):
        for name, q in queries.items():
            print(f"\n----- {name} cube: paste into https://www.gbif.org/occurrence/download/sql -----\n{q}\n")
        print("Then save both zip files into", CUBE)
        return 0
    log_p = CUBE / "requests.json"
    reqs = json.loads(log_p.read_text()) if log_p.exists() else {}
    if a.submit:
        user = input("GBIF username (not email): ").strip()
        auth = (user, getpass.getpass("GBIF password (not stored): "))
        for name, q in queries.items():
            key = submit(q, auth)
            reqs[name] = {"key": key, "submitted": time.strftime("%Y-%m-%d %H:%M:%S"), "n_species_keys": len(keys) if name == "species" else None}
            print(f"submitted {name} cube: download key {key}")
        log_p.write_text(json.dumps(reqs, indent=1))
    pending = {n: r for n, r in reqs.items() if not (CUBE / f"{r['key']}.zip").exists()}
    while pending:
        for name, r in list(pending.items()):
            st = json.loads(_req(f"{API}/{r['key']}"))
            r.update({"status": st.get("status"), "doi": st.get("doi"), "totalRecords": st.get("totalRecords"), "size": st.get("size")})
            print(time.strftime("%H:%M:%S"), name, r["key"], st.get("status"))
            if st.get("status") == "SUCCEEDED":
                data = _req(f"{API}/request/{r['key']}.zip")
                (CUBE / f"{r['key']}.zip").write_bytes(data)
                r["downloaded"] = time.strftime("%Y-%m-%d %H:%M:%S")
                print(f"  saved {CUBE / (r['key'] + '.zip')} ({len(data) / 1e6:.1f} MB); cite DOI {st.get('doi')}")
                pending.pop(name)
            elif st.get("status") in ("FAILED", "KILLED", "CANCELLED"):
                print("  GBIF could not run this query; see the email from GBIF or run --print-sql and try on gbif.org")
                pending.pop(name)
        log_p.write_text(json.dumps(reqs, indent=1))
        if pending:
            time.sleep(60)
    print("Done. Now run BUILD_AND_RUN.bat (the build picks the cubes up automatically).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
