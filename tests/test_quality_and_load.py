"""Data-test severities, quarantine, and an end-to-end idempotent load on the fixtures."""
import json

import duckdb
import pandas as pd
import pytest

from conftest import FIXTURES
from src.load import warehouse
from src.pipeline import run
from src.quality import checks
from src.quality.checks import QualityGate, StopPipeline


def _df():
    return pd.DataFrame({"iso3": ["LBN", "JOR", None], "year": [2020, 2020, 2020],
                         "twh": [5.0, -1.0, 3.0]})


def test_quarantine_sets_rows_aside_with_reason():
    gate = QualityGate({"src": "2026-11-14"})
    df = _df()
    kept = gate.row_test(df, checks.fails_range(df, "twh", low=0), name="t", table="stg",
                         test_type="value_range", severity="quarantine", reason="negative",
                         source="src", key=["iso3", "year"])
    q = gate.quarantine_frame()
    assert len(kept) == 2 and len(q) == 1
    assert q.loc[0, "record_key"] == "JOR|2020" and q.loc[0, "reason"] == "negative"
    assert json.loads(q.loc[0, "record_json"])["twh"] == -1.0 and q.loc[0, "snapshot_date"] == "2026-11-14"


def test_stop_raises_and_warn_keeps_rows():
    df = _df()
    gate = QualityGate()
    kept = gate.row_test(df, checks.fails_not_null(df, ["iso3"]), name="w", table="t",
                         test_type="not_null", severity="warn", reason="r", source="s", key=["year"])
    assert len(kept) == 3 and gate.results[-1].status == "warn"
    with pytest.raises(StopPipeline):
        gate.row_test(df, checks.fails_not_null(df, ["iso3"]), name="s", table="t",
                      test_type="not_null", severity="stop", reason="r", source="s", key=["year"])


def test_relationship_and_accepted_values_helpers():
    child = pd.DataFrame({"k": [1, 2, 9]})
    parent = pd.DataFrame({"k": [1, 2]})
    assert checks.fails_relationship(child, "k", parent, "k").tolist() == [False, False, True]
    assert checks.fails_accepted_values(pd.DataFrame({"c": ["LBN", "SYR"]}), "c",
                                        {"LBN"}).tolist() == [False, True]


def test_pipeline_end_to_end_is_idempotent(tmp_path):
    db = tmp_path / "wh.duckdb"
    first = run(FIXTURES, db, skip_extract=True)
    second = run(FIXTURES, db, skip_extract=True, verify_idempotency=True)
    assert first["checksums"] == second["checksums"]
    acc = first["accounting"]["owid_energy"]
    assert acc["entered"] == acc["loaded"] + acc["quarantined"] + acc["out_of_scope"]
    with duckdb.connect(str(db), read_only=True) as con:
        assert con.execute("SELECT count(*) FROM fact_country_year").fetchone()[0] == 128
        dupes = con.execute("""SELECT count(*) FROM (SELECT country_key, year_key, source_key
                               FROM fact_generation GROUP BY ALL HAVING count(*) > 1)""").fetchone()[0]
        assert dupes == 0
        assert con.execute("SELECT count(*) FROM run_log WHERE status='success'").fetchone()[0] == 2
        lbn = con.execute("""SELECT round(change_vs_baseline_pct) FROM fact_country_year
                             JOIN dim_country USING (country_key)
                             WHERE iso3='LBN' AND year_key=2024""").fetchone()[0]
        assert lbn == -75


def test_failed_load_rolls_back(tmp_path):
    con = warehouse.connect(tmp_path / "wh.duckdb")
    good = pd.DataFrame({"country_key": [1], "iso3": ["LBN"], "country_name": ["Lebanon"],
                         "name_in_owid": ["Lebanon"], "name_in_worldbank": ["Lebanon"],
                         "is_focus_country": [True]})
    warehouse.load_tables(con, {"dim_country": good})
    bad = pd.concat([good, good])  # duplicate primary key -> the insert fails
    with pytest.raises(Exception):
        warehouse.load_tables(con, {"dim_country": bad})
    assert con.execute("SELECT count(*) FROM dim_country").fetchone()[0] == 1  # old table intact
    con.close()
