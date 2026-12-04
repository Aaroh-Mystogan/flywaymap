"""API clients are tested with mocked transport only (no network in CI)."""
import io

import pandas as pd
import pytest

from flywaymap import io_ebird, io_gbif, io_movebank

CSV = ("timestamp,location-long,location-lat,individual-local-identifier,individual-taxon-canonical-name,visible\n"
       "2021-05-01 10:00:00.000,10.5,50.2,B1,Ciconia ciconia,true\n"
       "2021-05-01 11:00:00.000,10.6,50.3,B1,Ciconia ciconia,false\n")


def test_movebank_csv_mapping(tmp_path):
    f = tmp_path / "m.csv"
    f.write_text(CSV)
    df = io_movebank.read_csv(str(f))
    assert list(df.columns[:4]) == ["bird_id", "species", "timestamp", "lat"] or {"bird_id", "lat", "lon", "species"} <= set(df.columns)
    assert df["visible"].tolist() == [True, False]


def test_movebank_fetch_and_licence_page():
    ok = io_movebank.fetch_events(1, "u", "p", http=lambda *a, **k: CSV.encode())
    assert len(ok) == 2
    page = b"<html>licence ... 0123456789abcdef0123456789abcdef </html>"
    with pytest.raises(PermissionError, match="0123456789abcdef0123456789abcdef"):
        io_movebank.fetch_events(1, "u", "p", http=lambda *a, **k: page)


def test_ebird_parse():
    rows = [{"speciesCode": "whisto1", "comName": "White Stork", "lat": 1.0, "lng": 2.0, "obsDt": "2021-05-01 08:00", "subId": "S1", "howMany": 3}]
    df = io_ebird.recent_by_region("DE", "key", http=lambda *a, **k: rows)
    assert df.loc[0, "checklist_id"] == "S1" and df.loc[0, "lon"] == 2.0
    assert io_ebird.recent_by_region("DE", "key", http=lambda *a, **k: []).empty


def test_gbif_paging():
    pages = [{"results": [{"species": "A", "decimalLatitude": 1, "decimalLongitude": 2, "eventDate": "2020-05-01"}], "endOfRecords": False},
             {"results": [{"species": "A", "decimalLatitude": 1, "decimalLongitude": 2, "eventDate": "2020-05-02"}, {"species": "A"}], "endOfRecords": True}]
    it = iter(pages)
    df = io_gbif.occurrences(1, http=lambda *a, **k: next(it))
    assert len(df) == 2  # the record without coordinates is dropped
