"""Idempotent loading of the star schema into DuckDB.

Every warehouse table is replaced inside ONE transaction (delete everything, insert the
new rows, commit). If anything fails, the transaction is rolled back and the previous
version of every table stays in place. Because the surrogate keys are deterministic
(sorted natural keys, the year itself for dim_year), a second run on the same raw data
produces exactly the same tables, which table_checksums() proves.
"""
import hashlib
import logging
from pathlib import Path

import duckdb

log = logging.getLogger(__name__)

SCHEMA_FILE = Path(__file__).with_name("schema.sql")

# Insert order: dimensions before facts. Delete order is the reverse.
WAREHOUSE_TABLES = ["dim_country", "dim_energy_source", "dim_year",
                    "fact_generation", "fact_country_year", "quarantine", "test_results"]


def connect(db_path, read_only=False):
    db_path = Path(db_path)
    if not read_only:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(db_path), read_only=read_only)


def create_schema(con):
    con.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


def table_columns(con, table):
    return [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = ? ORDER BY ordinal_position", [table]).fetchall()]


def load_tables(con, frames):
    """Replace every table in `frames` (name -> DataFrame) in a single transaction."""
    create_schema(con)
    con.execute("BEGIN TRANSACTION")
    try:
        for table in reversed(WAREHOUSE_TABLES):
            if table in frames:
                con.execute(f"DELETE FROM {table}")
        for table in WAREHOUSE_TABLES:
            if table not in frames:
                continue
            cols = table_columns(con, table)
            df = frames[table][cols]
            con.register("incoming", df)
            con.execute(f"INSERT INTO {table} ({', '.join(cols)}) SELECT {', '.join(cols)} FROM incoming")
            con.unregister("incoming")
            log.info("loaded %-18s %6d rows", table, len(df))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        log.error("load failed: transaction rolled back, the previous tables are unchanged")
        raise


def table_checksums(con, tables=WAREHOUSE_TABLES):
    """Row count and a content hash of every table, independent of physical row order."""
    out = {}
    for table in tables:
        df = con.execute(f"SELECT * FROM {table}").df()
        df = df.sort_values(list(df.columns)).reset_index(drop=True)
        digest = hashlib.md5(df.to_csv(index=False, float_format="%.10g").encode()).hexdigest()
        out[table] = (len(df), digest[:12])
    return out


def append_run_log(con, row):
    create_schema(con)
    con.execute(
        "INSERT INTO run_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [row["run_id"], row["started_at"], row.get("finished_at"), row["status"], row["mode"],
         row.get("rows_extracted"), row.get("rows_loaded"), row.get("rows_quarantined"),
         row.get("message")],
    )


def read_sql(db_path, sql, params=None):
    """Read-only query helper (used by the dashboard)."""
    with connect(db_path, read_only=True) as con:
        return con.execute(sql, params or []).df()

