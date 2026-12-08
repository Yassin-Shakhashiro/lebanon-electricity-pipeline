"""The pipeline, step by step: extract -> stage -> test -> join and model -> test -> load."""
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd

from src import config
from src.extract import manifest, owid_energy, worldbank
from src.load import warehouse
from src.quality import checks
from src.quality.checks import QualityGate
from src.transform import model, rules, staging

log = logging.getLogger("pipeline")

# Entities without an ISO3 code in the OWID file: aggregates vs. historical entities.
CONTINENTS = {"World", "Africa", "Asia", "Europe", "North America", "South America", "Oceania",
              "European Union (27)"}
WB_RANGES = {  # BR: plausible value range of each indicator
    "SP.POP.TOTL": (1, 2_000_000_000),
    "EG.ELC.ACCS.ZS": (0, 100),
    "NY.GDP.MKTP.KD.ZG": (-50, 50),
}


def extract_all(raw_dir):
    log.info("=== EXTRACT ===")
    owid_energy.extract(raw_dir)
    worldbank.extract(raw_dir)


def snapshot_dates(raw_dir):
    dates = {}
    for m in manifest.read_manifest(raw_dir):
        src = "owid_energy" if m["source"] == "owid_energy" else "worldbank"
        dates[src] = min(dates.get(src, m["extracted_at"]), m["extracted_at"])[:10]
    return dates


def _aggregate_reason(names):
    is_aggregate = (names.str.contains(r"\(", regex=True) | names.isin(CONTINENTS)
                    | names.str.contains("countries", case=False))
    return pd.Series(
        ["no ISO3 code: regional, economic or income aggregate, not a country" if a else
         "no ISO3 code: historical or unrecognised entity" for a in is_aggregate],
        index=names.index)


def transform_and_test(raw_dir, gate, cfg=config):
    """Stage both sources, run the data tests, join, apply the rules, build the star schema."""
    log.info("=== STAGE ===")
    owid = staging.stage_owid(raw_dir)
    wb = staging.stage_worldbank(raw_dir)
    owid_dupes = owid.attrs.get("duplicates_removed", 0)
    wb_dupes = wb.attrs.get("duplicates_removed", 0)
    owid_raw, wb_raw = len(owid) + owid_dupes, len(wb) + wb_dupes

    log.info("=== TEST staging tables ===")
    # --- OWID ---
    owid = gate.row_test(owid, owid["iso3"].isna(), name="owid_iso3_not_null",
                         table="stg_owid_energy", test_type="not_null", severity="quarantine",
                         reason=_aggregate_reason(owid["country_name"]), source="owid_energy",
                         key=["country_name", "year"])
    gate.row_test(owid, checks.fails_unique(owid, ["iso3", "year"]), name="owid_unique_iso3_year",
                  table="stg_owid_energy", test_type="unique", severity="stop",
                  reason="duplicate key", source="owid_energy", key=["iso3", "year"])

    scope = rules.in_scope(owid, cfg.COUNTRIES, cfg.START_YEAR, cfg.END_YEAR)  # BR-0
    out_of_scope = int((~scope).sum())
    owid = owid.loc[scope]
    log.info("BR-0 scope: %d country-years in scope, %d outside the question "
             "(other countries or before %d)", len(owid), out_of_scope, cfg.START_YEAR)

    owid = gate.row_test(owid, checks.fails_not_null(owid, ["generation_twh"]),
                         name="owid_generation_not_null", table="stg_owid_energy",
                         test_type="not_null", severity="quarantine",
                         reason="total electricity generation missing", source="owid_energy",
                         key=["iso3", "year"])
    twh_cols = ["generation_twh"] + [f"{s}_twh" for s in staging.SOURCES]
    negative = pd.concat([checks.fails_range(owid, c, low=0) for c in twh_cols], axis=1).any(axis=1)
    owid = gate.row_test(owid, negative, name="owid_generation_non_negative",
                         table="stg_owid_energy", test_type="value_range",
                         severity="quarantine", reason="negative generation (TWh)",
                         source="owid_energy", key=["iso3", "year"])
    src_sum = owid[[f"{s}_twh" for s in staging.SOURCES]].sum(axis=1, min_count=1)
    gap = (src_sum - owid["generation_twh"]).abs()
    gate.row_test(owid, gap > (0.02 * owid["generation_twh"]).clip(lower=0.1),
                  name="owid_sources_sum_to_total", table="stg_owid_energy",
                  test_type="reconciliation", severity="warn",
                  reason="sources do not add up to the total", source="owid_energy",
                  key=["iso3", "year"])

    # --- World Bank ---
    gate.row_test(wb, checks.fails_unique(wb, ["iso3", "year", "indicator_code"]),
                  name="wb_unique_country_year_indicator", table="stg_worldbank",
                  test_type="unique", severity="stop", reason="duplicate key",
                  source="worldbank", key=["iso3", "year", "indicator_code"])
    key = ["iso3", "year", "indicator_code"]
    wb = gate.row_test(wb, checks.fails_not_null(wb, ["iso3", "year", "indicator_code"]),
                       name="wb_key_not_null", table="stg_worldbank", test_type="not_null",
                       severity="quarantine", reason="missing country, year or indicator",
                       source="worldbank", key=key)
    wb = gate.row_test(wb, checks.fails_accepted_values(wb, "indicator_code", worldbank.INDICATORS),
                       name="wb_accepted_indicator", table="stg_worldbank",
                       test_type="accepted_values", severity="quarantine",
                       reason="indicator not requested by the pipeline", source="worldbank", key=key)
    wb = gate.row_test(wb, checks.fails_accepted_values(wb, "iso3", cfg.COUNTRIES),
                       name="wb_accepted_country", table="stg_worldbank",
                       test_type="accepted_values", severity="quarantine",
                       reason="country outside the question's scope", source="worldbank", key=key)
    out_of_range = pd.Series(False, index=wb.index)
    for code, (low, high) in WB_RANGES.items():
        sel = wb["indicator_code"] == code
        out_of_range |= sel & checks.fails_range(wb, "value", low, high)
    wb = gate.row_test(wb, out_of_range, name="wb_value_range", table="stg_worldbank",
                       test_type="value_range", severity="quarantine",
                       reason="value outside the plausible range of its indicator",
                       source="worldbank", key=key)
    owid_keys = pd.MultiIndex.from_frame(owid[["iso3", "year"]])
    no_match = ~pd.MultiIndex.from_frame(wb[["iso3", "year"]]).isin(owid_keys)
    wb = gate.row_test(wb, pd.Series(no_match, index=wb.index),
                       name="wb_relationship_owid_country_year", table="stg_worldbank",
                       test_type="relationships", severity="quarantine",
                       reason="no OWID generation row for this country-year "
                              "(year not yet published in the OWID file)",
                       source="worldbank", key=key)

    log.info("=== JOIN and BUSINESS RULES ===")
    wb_wide = model.pivot_worldbank(wb)
    joined, join_stats = model.join_with_checks(owid, wb_wide, ["iso3", "year"],
                                                "owid x worldbank on (iso3, year)")
    gate.table_test(join_stats["before"] == join_stats["after"], name="join_row_count_preserved",
                    table="owid x worldbank", test_type="row_count", severity="stop",
                    detail=f"{join_stats['before']} rows before, {join_stats['after']} after, "
                           f"{join_stats['matched']} matched")
    cy = model.apply_rules(joined.reset_index(drop=True), cfg.BASELINE_YEAR)

    both = cy["population"].notna() & cy["population_owid"].notna()
    diff = ((cy["population"] - cy["population_owid"]).abs() / cy["population_owid"])[both]
    n_diff = int((diff > 0.02).sum())
    gate.table_test(n_diff == 0, name="population_reconciliation", table="fact_country_year",
                    test_type="reconciliation", severity="warn", failed_rows=n_diff,
                    detail=f"{n_diff} country-years where World Bank and OWID population "
                           f"differ by more than 2% (max {diff.max() * 100:.2f}%)")

    log.info("=== MODEL (star schema) ===")
    owid_names = owid.drop_duplicates("iso3").set_index("iso3")["country_name"]
    dim_country, dim_source, dim_year = model.build_dimensions(
        cfg.COUNTRIES, cfg.START_YEAR, cfg.END_YEAR, cfg.BASELINE_YEAR, cfg.FOCUS_COUNTRY,
        cy.drop_duplicates("iso3").set_index("iso3")["country_name_wb"], owid_names)
    fact_gen, fact_cy, not_reported = model.build_facts(cy, dim_country, dim_source)

    log.info("=== TEST warehouse tables ===")
    for fact_name, fact in (("fact_generation", fact_gen), ("fact_country_year", fact_cy)):
        orphans = int((checks.fails_relationship(fact, "country_key", dim_country, "country_key")
                       | checks.fails_relationship(fact, "year_key", dim_year, "year_key")).sum())
        if "source_key" in fact:
            orphans += int(checks.fails_relationship(fact, "source_key", dim_source,
                                                     "source_key").sum())
        gate.table_test(orphans == 0, name=f"{fact_name}_relationships", table=fact_name,
                        test_type="relationships", severity="stop", failed_rows=orphans,
                        detail=f"{orphans} fact rows without a matching dimension row")
    pk_dupes = int(fact_gen.duplicated(["country_key", "year_key", "source_key"]).sum())
    gate.table_test(pk_dupes == 0, name="fact_generation_unique_grain", table="fact_generation",
                    test_type="unique", severity="stop", failed_rows=pk_dupes,
                    detail=f"{pk_dupes} duplicate (country, year, source) rows")
    has_baseline = set(cy.loc[cy["year"] == cfg.BASELINE_YEAR, "iso3"])
    missing_base = sorted(set(cfg.COUNTRIES) - has_baseline)
    gate.table_test(len(fact_cy) >= cfg.MIN_COUNTRY_YEARS and not missing_base,
                    name="row_count_and_baseline", table="fact_country_year",
                    test_type="row_count", severity="stop",
                    detail=f"{len(fact_cy)} country-years loaded (minimum {cfg.MIN_COUNTRY_YEARS}); "
                           f"countries without a {cfg.BASELINE_YEAR} baseline: {missing_base or 'none'}")
    latest = int(cy["year"].max())
    gate.table_test(latest >= datetime.now().year - 3, name="freshness_latest_year",
                    table="fact_country_year", test_type="freshness", severity="warn",
                    detail=f"latest year with generation data: {latest}")

    accounting = {
        "owid_energy": {
            "entered": owid_raw,
            "duplicates_removed": owid_dupes,
            "quarantined": gate.quarantined_count("owid_energy"),
            "out_of_scope": out_of_scope,
            "loaded": len(fact_cy),
        },
        "worldbank": {
            "entered": wb_raw,
            "duplicates_removed": wb_dupes,
            "quarantined": gate.quarantined_count("worldbank"),
            "out_of_scope": 0,
            "loaded": len(wb),
            "loaded_as_missing": int(wb["value"].isna().sum()),
        },
        "fact_generation": {"rows": len(fact_gen), "not_reported_at_source": not_reported},
    }
    for src in ("owid_energy", "worldbank"):
        a = accounting[src]
        total = a["loaded"] + a["quarantined"] + a["out_of_scope"] + a["duplicates_removed"]
        gate.table_test(total == a["entered"], name=f"row_accounting_{src}", table=src,
                        test_type="row_count", severity="stop",
                        detail=f"entered {a['entered']} = loaded {a['loaded']} + quarantined "
                               f"{a['quarantined']} + out of scope {a['out_of_scope']} + "
                               f"duplicates {a['duplicates_removed']} -> {total}")

    frames = {
        "dim_country": dim_country, "dim_energy_source": dim_source, "dim_year": dim_year,
        "fact_generation": fact_gen, "fact_country_year": fact_cy,
        "quarantine": gate.quarantine_frame(), "test_results": gate.results_frame(),
    }
    return frames, accounting


def run(raw_dir=config.RAW_DIR, db_path=config.DB_PATH, skip_extract=False,
        verify_idempotency=False):
    """Run the whole pipeline once; return a summary dict. Raises on failure."""
    raw_dir, db_path = Path(raw_dir), Path(db_path)
    started = datetime.now()
    run_id = started.strftime("%Y%m%dT%H%M%S%f")
    mode = "skip-extract" if skip_extract else "full"
    log.info("run %s started (mode=%s, raw=%s, db=%s)", run_id, mode, raw_dir, db_path)
    summary = {"run_id": run_id, "started_at": started, "mode": mode, "status": "failed"}
    try:
        if skip_extract:
            log.info("=== EXTRACT skipped: using the raw layer already in %s ===", raw_dir)
        else:
            extract_all(raw_dir)
        gate = QualityGate(snapshot_dates(raw_dir))
        frames, accounting = transform_and_test(raw_dir, gate)

        log.info("=== LOAD ===")
        with warehouse.connect(db_path) as con:
            warehouse.load_tables(con, frames)
            checksums = warehouse.table_checksums(con)
            if verify_idempotency:
                log.info("verifying idempotency: loading the same data a second time")
                warehouse.load_tables(con, frames)
                second = warehouse.table_checksums(con)
                if second != checksums:
                    raise checks.StopPipeline("idempotency check failed: tables changed on re-load")
                log.info("idempotency verified: identical row counts and content hashes")
        summary.update(status="success", accounting=accounting, checksums=checksums,
                       tests=frames["test_results"])
        return summary
    except Exception as exc:
        summary["message"] = f"{type(exc).__name__}: {exc}"
        log.exception("run %s FAILED: %s", run_id, exc)
        raise
    finally:
        acc = summary.get("accounting", {})
        row = {
            "run_id": run_id, "started_at": started, "finished_at": datetime.now(),
            "status": summary["status"], "mode": mode,
            "rows_extracted": sum(acc.get(s, {}).get("entered", 0) for s in ("owid_energy", "worldbank")) or None,
            "rows_loaded": acc.get("fact_generation", {}).get("rows"),
            "rows_quarantined": sum(acc.get(s, {}).get("quarantined", 0) for s in ("owid_energy", "worldbank")) or None,
            "message": summary.get("message", "ok"),
        }
        try:
            with warehouse.connect(db_path) as con:
                warehouse.append_run_log(con, row)
        except Exception as log_exc:  # pragma: no cover - never hide the original error
            log.error("could not write run_log: %s", log_exc)
