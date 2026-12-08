"""Staging: one table per source, same grain as the raw data.

A staging step renames, casts, standardizes, turns placeholders into missing values,
removes duplicate versions and flags invalid rows. It never joins, aggregates or applies
business rules, and it never deletes a row silently: flagged rows go to quarantine later.
"""
import glob
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

# The nine energy sources that add up to total electricity generation in the OWID file.
SOURCES = ["coal", "gas", "oil", "nuclear", "hydro", "solar", "wind", "biofuel", "other_renewable"]

OWID_COLUMNS = {
    "country": "country_name",
    "iso_code": "iso3",
    "year": "year",
    "population": "population_owid",
    "electricity_generation": "generation_twh",
    "per_capita_electricity": "per_capita_kwh_owid",
    "coal_electricity": "coal_twh",
    "gas_electricity": "gas_twh",
    "oil_electricity": "oil_twh",
    "nuclear_electricity": "nuclear_twh",
    "hydro_electricity": "hydro_twh",
    "solar_electricity": "solar_twh",
    "wind_electricity": "wind_twh",
    "biofuel_electricity": "biofuel_twh",
    # "other renewables" excluding bioenergy, so the nine sources do not double count
    "other_renewable_exc_biofuel_electricity": "other_renewable_twh",
}
NUMERIC = [c for c in OWID_COLUMNS.values() if c not in ("country_name", "iso3", "year")]

# Text that some files use for "no value"; turned into real missing values.
PLACEHOLDERS = ["", " ", "..", "-", "n/a", "N/A", "NA", "null", "None"]


def stage_owid(raw_dir):
    """stg_owid_energy: one row per entity (country or aggregate) and year."""
    path = Path(raw_dir) / "owid_energy_data.csv"
    raw = pd.read_csv(path, encoding="utf-8", dtype=str, keep_default_na=False)
    n_raw = len(raw)

    df = raw[list(OWID_COLUMNS)].rename(columns=OWID_COLUMNS)
    df = df.replace(PLACEHOLDERS, np.nan)                      # placeholders -> missing
    df["country_name"] = df["country_name"].str.strip()
    df["iso3"] = df["iso3"].str.strip().str.upper()
    df["year"] = pd.to_numeric(df["year"], errors="coerce").astype("Int64")
    for col in NUMERIC:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    df[NUMERIC] = df[NUMERIC].replace([np.inf, -np.inf], np.nan)

    before = len(df)
    df = df.drop_duplicates(["country_name", "year"], keep="last")  # one version per entity-year
    dupes = before - len(df)
    df = df.sort_values(["country_name", "year"]).reset_index(drop=True)
    log.info("stg_owid_energy: %d raw rows -> %d staged rows (%d duplicate versions removed)",
             n_raw, len(df), dupes)
    df.attrs["duplicates_removed"] = dupes
    return df


def stage_worldbank(raw_dir):
    """stg_worldbank: one row per country, year and indicator (long format, as delivered)."""
    files = sorted(glob.glob(str(Path(raw_dir) / "worldbank_*_p*.json")))
    rows = []
    for f in files:
        meta, data = json.loads(Path(f).read_text(encoding="utf-8"))
        for r in data or []:
            rows.append({
                "iso3": r.get("countryiso3code"),
                "country_name_wb": (r.get("country") or {}).get("value"),
                "year": r.get("date"),
                "indicator_code": (r.get("indicator") or {}).get("id"),
                "indicator_name": (r.get("indicator") or {}).get("value"),
                "value": r.get("value"),
                "source_file": Path(f).name,
            })
    df = pd.DataFrame(rows, columns=["iso3", "country_name_wb", "year", "indicator_code",
                                     "indicator_name", "value", "source_file"])
    n_raw = len(df)
    df = df.replace(PLACEHOLDERS, np.nan)
    df["iso3"] = df["iso3"].astype("string").str.strip().str.upper()
    df["indicator_code"] = df["indicator_code"].astype("string").str.strip()
    df["year"] = pd.to_numeric(df["year"], errors="coerce").astype("Int64")
    df["value"] = pd.to_numeric(df["value"], errors="coerce").astype("float64")  # null -> NaN

    before = len(df)
    df = df.drop_duplicates(["iso3", "year", "indicator_code"], keep="last")
    dupes = before - len(df)
    df = df.sort_values(["indicator_code", "iso3", "year"]).reset_index(drop=True)
    log.info("stg_worldbank: %d raw records from %d pages -> %d staged rows "
             "(%d duplicates removed, %d missing values)",
             n_raw, len(files), len(df), dupes, int(df["value"].isna().sum()))
    df.attrs["duplicates_removed"] = dupes
    return df
