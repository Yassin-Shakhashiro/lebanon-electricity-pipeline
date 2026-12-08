"""Joins and the star schema: from the two clean staging tables to dimensions and facts.

Grain of the main fact (fact_generation): one energy source, in one country, in one year.
Grain of the companion fact (fact_country_year): one country in one year.
Both facts share the same conformed dimensions (dim_country, dim_year); fact_generation
also uses dim_energy_source.
"""
import logging

import pandas as pd

from src.quality.checks import StopPipeline
from src.transform import rules
from src.transform.staging import SOURCES
from src.extract.worldbank import INDICATORS

log = logging.getLogger(__name__)


def pivot_worldbank(stg_wb):
    """Long (country, year, indicator) -> wide (country, year). The key is unique (tested)."""
    wide = (stg_wb.pivot(index=["iso3", "year"], columns="indicator_code", values="value")
            .rename(columns=INDICATORS)
            .reset_index())
    wide.columns.name = None
    for col in INDICATORS.values():
        if col not in wide:
            wide[col] = float("nan")
    names = stg_wb.drop_duplicates("iso3").set_index("iso3")["country_name_wb"]
    wide["country_name_wb"] = wide["iso3"].map(names)
    return wide


def join_with_checks(left, right, on, name):
    """Left join with the two checks of Week 6: unique key before, same row count after."""
    if right.duplicated(on).any():
        raise StopPipeline(f"{name}: join key {on} is not unique in the right table")
    n_before = len(left)
    joined = left.merge(right, on=on, how="left", validate="one_to_one", indicator=True)
    n_after = len(joined)
    matched = int((joined["_merge"] == "both").sum())
    log.info("join %s: %d rows before, %d rows after, %d matched, %d without a match",
             name, n_before, n_after, matched, n_before - matched)
    if n_after != n_before:
        raise StopPipeline(f"{name}: row count changed from {n_before} to {n_after}")
    return joined.drop(columns="_merge"), {"before": n_before, "after": n_after,
                                           "matched": matched, "unmatched_left": n_before - matched}


def apply_rules(cy, baseline_year):
    """Business rules BR-1 to BR-4 on the joined country-year table."""
    cy = cy.copy()
    cy["population"], cy["population_source"] = rules.choose_population(
        cy["population"].values, cy["population_owid"].values)
    cy["population"] = cy["population"].values
    cy["population_source"] = cy["population_source"].values
    cy["generation_per_capita_kwh"] = rules.per_capita_kwh(cy["generation_twh"].values,
                                                           cy["population"].values).values
    cy["change_vs_baseline_pct"] = rules.change_vs_baseline(
        cy, "generation_per_capita_kwh", baseline_year).values
    cy["solar_gap_fill_pct"] = rules.solar_gap_fill_pct(cy, baseline_year).values
    return cy


def build_dimensions(countries, start_year, end_year, baseline_year, focus, wb_names, owid_names):
    dim_country = pd.DataFrame({"iso3": sorted(countries)})
    dim_country.insert(0, "country_key", range(1, len(dim_country) + 1))
    dim_country["country_name"] = dim_country["iso3"].map(countries)
    dim_country["name_in_owid"] = dim_country["iso3"].map(owid_names)
    dim_country["name_in_worldbank"] = dim_country["iso3"].map(wb_names)
    dim_country["is_focus_country"] = dim_country["iso3"] == focus

    dim_energy_source = pd.DataFrame({"source_code": SOURCES})
    dim_energy_source.insert(0, "source_key", range(1, len(SOURCES) + 1))
    dim_energy_source["source_name"] = [rules.SOURCE_INFO[s][0] for s in SOURCES]
    dim_energy_source["category"] = [rules.category_of(s) for s in SOURCES]
    dim_energy_source["is_renewable"] = dim_energy_source["category"] == "renewable"
    dim_energy_source["is_low_carbon"] = dim_energy_source["category"] != "fossil"

    years = list(range(start_year, end_year + 1))
    dim_year = pd.DataFrame({"year_key": years, "year": years})
    dim_year["decade"] = (dim_year["year"] // 10) * 10
    dim_year["period"] = [rules.period_of(y, baseline_year) for y in years]
    dim_year["years_since_baseline"] = dim_year["year"] - baseline_year
    dim_year["is_baseline_year"] = dim_year["year"] == baseline_year
    return dim_country, dim_energy_source, dim_year


def build_facts(cy, dim_country, dim_energy_source):
    keys = dim_country.set_index("iso3")["country_key"]
    cy = cy.assign(country_key=cy["iso3"].map(keys), year_key=cy["year"].astype(int))

    fact_country_year = cy[[
        "country_key", "year_key", "generation_twh", "population", "population_source",
        "generation_per_capita_kwh", "change_vs_baseline_pct", "solar_gap_fill_pct",
        "electricity_access_pct", "gdp_growth_pct",
    ]].rename(columns={"generation_twh": "total_generation_twh"})

    long = cy.melt(id_vars=["country_key", "year_key", "generation_twh", "population"],
                   value_vars=[f"{s}_twh" for s in SOURCES],
                   var_name="source_code", value_name="generation_twh_src")
    long["source_code"] = long["source_code"].str.removesuffix("_twh")
    not_reported = int(long["generation_twh_src"].isna().sum())
    long = long.dropna(subset=["generation_twh_src"])  # a missing measurement is not a zero
    long["source_key"] = long["source_code"].map(
        dim_energy_source.set_index("source_code")["source_key"])
    long["share_of_generation_pct"] = rules.share_pct(long["generation_twh_src"].values,
                                                      long["generation_twh"].values).values
    long["generation_per_capita_kwh"] = rules.per_capita_kwh(
        long["generation_twh_src"].values, long["population"].values).values
    fact_generation = long[[
        "country_key", "year_key", "source_key", "generation_twh_src",
        "share_of_generation_pct", "generation_per_capita_kwh",
    ]].rename(columns={"generation_twh_src": "generation_twh"})

    fact_generation = fact_generation.sort_values(["country_key", "year_key", "source_key"])
    fact_country_year = fact_country_year.sort_values(["country_key", "year_key"])
    log.info("fact_generation: %d rows (%d source-years not reported at source, not loaded)",
             len(fact_generation), not_reported)
    return (fact_generation.reset_index(drop=True), fact_country_year.reset_index(drop=True),
            not_reported)
