"""Business rules: each decision written once, with its parameters passed in, and tested.

BR-0  Scope           Keep the five countries of the question and the years START..END.
BR-1  Per person      kWh per person = TWh x 1e9 / population. Population comes from the
                      World Bank (the API source); if it is missing, OWID's population is
                      used and the row records population_source = 'owid'.
BR-2  Change vs 2019  % change of kWh per person against the same country's 2019 value
                      (the last year before the crisis); the baseline year is a parameter.
BR-3  Share           share of a source = source TWh / total TWh x 100, recomputed from TWh
                      so that the shares of one country-year always add up to 100.
BR-4  Solar gap fill  for a country whose generation fell materially (by more than 10%)
                      below its baseline: (solar TWh - baseline solar TWh) /
                      (baseline total - total) x 100, i.e. the part of the lost generation
                      that new solar replaced. Small dips are left empty: dividing by a
                      tiny loss gives meaningless values (Cyprus 2021 would show 833%).
BR-5  Period          before crisis (< 2019), crisis (2019-2021), after collapse (>= 2022).
BR-6  Category        coal, gas, oil -> fossil; nuclear -> nuclear;
                      hydro, solar, wind, biofuel, other renewable -> renewable.
"""
import numpy as np
import pandas as pd

KWH_PER_TWH = 1e9

SOURCE_INFO = {  # code: (display name, category)
    "coal": ("Coal", "fossil"),
    "gas": ("Gas", "fossil"),
    "oil": ("Oil", "fossil"),
    "nuclear": ("Nuclear", "nuclear"),
    "hydro": ("Hydro", "renewable"),
    "solar": ("Solar", "renewable"),
    "wind": ("Wind", "renewable"),
    "biofuel": ("Bioenergy", "renewable"),
    "other_renewable": ("Other renewables", "renewable"),
}


def in_scope(df, countries, start_year, end_year):
    """BR-0: boolean mask of rows inside the question's scope."""
    return df["iso3"].isin(list(countries)) & df["year"].between(start_year, end_year)


def per_capita_kwh(twh, population):
    """BR-1: kWh per person; missing when the population is missing or not positive."""
    twh = pd.Series(twh, dtype="float64")
    pop = pd.Series(population, dtype="float64").where(lambda p: p > 0)
    return twh * KWH_PER_TWH / pop


def choose_population(wb_population, owid_population):
    """BR-1: World Bank population first, OWID as fallback; returns (population, source)."""
    wb = pd.Series(wb_population, dtype="float64")
    owid = pd.Series(owid_population, dtype="float64")
    population = wb.where(wb > 0, owid)
    source = np.where(wb > 0, "worldbank", np.where(owid > 0, "owid", None))
    return population, pd.Series(source, index=population.index, dtype="object")


def change_vs_baseline(df, value_col, baseline_year, key="iso3"):
    """BR-2: % change of value_col against the same key's value in baseline_year."""
    base = df.loc[df["year"] == baseline_year].set_index(key)[value_col]
    baseline = df[key].map(base)
    return (df[value_col] / baseline.where(baseline > 0) - 1) * 100


def share_pct(part, total):
    """BR-3: share in percent; missing when the total is zero or missing."""
    total = pd.Series(total, dtype="float64")
    return pd.Series(part, dtype="float64") / total.where(total > 0) * 100


def solar_gap_fill_pct(df, baseline_year, key="iso3", total_col="generation_twh",
                       solar_col="solar_twh", min_drop_pct=10.0):
    """BR-4: % of the generation lost since baseline_year that new solar replaced."""
    base = df.loc[df["year"] == baseline_year].set_index(key)
    base_total = df[key].map(base[total_col])
    base_solar = df[key].map(base[solar_col])
    lost = base_total - df[total_col]
    gained = df[solar_col] - base_solar
    material = lost > base_total * min_drop_pct / 100
    return (gained / lost.where(material) * 100).where(df["year"] > baseline_year)


def period_of(year, baseline_year=2019):
    """BR-5: period label of a year."""
    if year < baseline_year:
        return "before crisis"
    if year <= baseline_year + 2:
        return "crisis"
    return "after collapse"


def category_of(source_code):
    """BR-6: category of an energy source."""
    return SOURCE_INFO[source_code][1]
