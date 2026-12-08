"""One command runs the whole pipeline: extract -> stage -> test -> join -> load.

    python run_pipeline.py                     # full run (pulls both sources live)
    python run_pipeline.py --skip-extract      # rebuild from the raw layer already on disk
    python run_pipeline.py --verify-idempotency  # load twice and prove nothing changes

Every run writes a log file in logs/ and a row in the run_log table. Safe to re-run.
"""
import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from src import config
from src.pipeline import run


def setup_logging(log_dir):
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"pipeline_{datetime.now():%Y%m%d_%H%M%S}.log"
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)-24s %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    for handler in (logging.StreamHandler(sys.stdout), logging.FileHandler(log_file, encoding="utf-8")):
        handler.setFormatter(fmt)
        root.addHandler(handler)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return log_file


def print_summary(summary):
    log = logging.getLogger("summary")
    log.info("=== SUMMARY ===")
    acc = summary["accounting"]
    log.info("%-12s %8s %8s %12s %12s %8s", "source", "entered", "loaded", "quarantined",
             "out of scope", "dupes")
    for src in ("owid_energy", "worldbank"):
        a = acc[src]
        log.info("%-12s %8d %8d %12d %12d %8d", src, a["entered"], a["loaded"], a["quarantined"],
                 a["out_of_scope"], a["duplicates_removed"])
    log.info("fact_generation: %d rows (%d source-years not reported at source)",
             acc["fact_generation"]["rows"], acc["fact_generation"]["not_reported_at_source"])
    tests = summary["tests"]
    log.info("data tests: %d run, %d passed, %d quarantined rows, %d warnings",
             len(tests), int((tests["status"] == "pass").sum()),
             int(tests.loc[tests["status"] == "quarantined", "failed_rows"].sum()),
             int((tests["status"] == "warn").sum()))
    for table, (rows, digest) in summary["checksums"].items():
        log.info("checksum %-18s rows=%6d hash=%s", table, rows, digest)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Lebanon electricity pipeline (DSC 620)")
    parser.add_argument("--skip-extract", action="store_true",
                        help="do not call the sources; rebuild from the raw layer on disk")
    parser.add_argument("--verify-idempotency", action="store_true",
                        help="load twice and fail if any table changes")
    parser.add_argument("--raw-dir", default=config.RAW_DIR, help="raw layer folder")
    parser.add_argument("--db", default=config.DB_PATH, help="DuckDB warehouse file")
    parser.add_argument("--log-dir", default=config.LOG_DIR, help="folder for log files")
    args = parser.parse_args(argv)

    log_file = setup_logging(args.log_dir)
    try:
        summary = run(args.raw_dir, args.db, skip_extract=args.skip_extract,
                      verify_idempotency=args.verify_idempotency)
    except Exception:
        logging.getLogger("summary").error("pipeline failed, see %s", log_file)
        return 1
    print_summary(summary)
    logging.getLogger("summary").info("run %s succeeded in %.1fs; log: %s", summary["run_id"],
                                      (datetime.now() - summary["started_at"]).total_seconds(),
                                      log_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
