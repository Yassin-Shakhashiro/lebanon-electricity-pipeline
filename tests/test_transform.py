"""Staging, business rules and joins."""
import json

import numpy as np
import pandas as pd
import pytest

from src.quality.checks import StopPipeline
from src.transform import model, rules, staging
from src.extract.owid_energy import REQUIRED_COLUMNS


def test_stage_owid_renames_casts_nullifies_and_dedupes(tmp_path):
    cols = sorted(REQUIRED_COLUMNS)
    base = {c: "1" for c in cols}
    rows = [
        {**base, "country": " Lebanon ", "iso_code": "lbn", "year": "2020", "solar_electricity": ".."},
        {**base, "country": "Lebanon", "iso_code": "LBN", "year": "2020", "solar_electricity": "0.5"},
        {**base, "country": "Africa", "iso_code": "", "year": "2020"},
    ]
    pd.DataFrame(rows).to_csv(tmp_path / "owid_energy_data.csv", index=False)
    stg = staging.stage_owid(tmp_path)
    assert len(stg) == 2 and stg.attrs["duplicates_removed"] == 1  # newest version kept
    lb = stg[stg["country_name"] == "Lebanon"].iloc[0]
    assert lb["iso3"] == "LBN" and lb["solar_twh"] == 0.5 and stg["year"].dtype == "Int64"
    assert pd.isna(stg.loc[stg["country_name"] == "Africa", "iso3"]).all()  # "" -> missing


def test_stage_worldbank_turns_null_into_missing(tmp_path):
    rows = [{"countryiso3code": "LBN", "date": "2025", "value": None,
             "country": {"value": "Lebanon"}, "indicator": {"id": "EG.ELC.ACCS.ZS", "value": "x"}}]
    (tmp_path / "worldbank_EG.ELC.ACCS.ZS_p1.json").write_text(json.dumps([{}, rows]))
    stg = staging.stage_worldbank(tmp_path)
    assert len(stg) == 1 and np.isnan(stg.loc[0, "value"]) and stg.loc[0, "year"] == 2025


def test_per_capita_and_population_fallback():
    assert rules.per_capita_kwh([21.59], [5_794_594]).round(0).tolist() == [3726.0]
    assert np.isnan(rules.per_capita_kwh([1.0], [0]).iloc[0])  # no division by zero
    pop, src = rules.choose_population([np.nan, 100.0], [50.0, 60.0])
    assert pop.tolist() == [50.0, 100.0] and src.tolist() == ["owid", "worldbank"]


def test_change_vs_baseline_share_and_period_edges():
    df = pd.DataFrame({"iso3": ["LBN"] * 2, "year": [2019, 2024], "kwh": [4000.0, 1000.0]})
    assert rules.change_vs_baseline(df, "kwh", 2019).tolist() == [0.0, -75.0]
    assert rules.share_pct([1.0, 1.0], [4.0, 0.0]).tolist()[0] == 25.0
    assert np.isnan(rules.share_pct([1.0], [0.0]).iloc[0])
    assert [rules.period_of(y) for y in (2018, 2019, 2021, 2022)] == [
        "before crisis", "crisis", "crisis", "after collapse"]


def test_solar_gap_fill_only_for_material_drops():
    df = pd.DataFrame({"iso3": ["LBN", "LBN", "CYP", "CYP"], "year": [2019, 2024, 2019, 2021],
                       "generation_twh": [21.59, 5.34, 5.15, 5.12],
                       "solar_twh": [0.12, 1.60, 0.20, 0.45]})
    fill = rules.solar_gap_fill_pct(df, 2019)
    assert round(fill.iloc[1], 1) == 9.1           # 1.48 TWh of 16.25 TWh lost
    assert np.isnan(fill.iloc[3])                  # Cyprus dipped < 10%: no meaningless 833%


def test_join_keeps_row_count_and_stops_on_fan_out():
    left = pd.DataFrame({"iso3": ["LBN", "JOR"], "year": [2020, 2020]})
    right = pd.DataFrame({"iso3": ["LBN"], "year": [2020], "gdp": [-21.4]})
    joined, stats = model.join_with_checks(left, right, ["iso3", "year"], "t")
    assert len(joined) == 2 and stats["matched"] == 1 and stats["unmatched_left"] == 1
    with pytest.raises(StopPipeline):  # a duplicated key would multiply rows
        model.join_with_checks(left, pd.concat([right, right]), ["iso3", "year"], "t")
