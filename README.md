# Lebanon's electricity collapse and the shift to solar

DSC 620 Data Engineering, course project. Yassine Shakhashiro (202201261), working alone.

**Question.** How far did electricity generation per person fall in Lebanon after the 2019
crisis, how much of the gap did solar fill, and how does Lebanon compare with Jordan, Egypt,
Turkey and Cyprus in generation, energy mix, access to electricity and economic growth?

**Users.** Energy-policy researchers, NGOs and municipalities planning solar projects, and
journalists covering the electricity crisis.

**Answer (data of November 2026).** Lebanon generated 3,726 kWh per person in 2019 and
920 kWh in 2024 (-75%, low point -80% in 2022). Solar grew from 0.12 to 1.60 TWh and is now
30% of what Lebanon generates, but it replaced only 9% of the 16.25 TWh lost since 2019.
Every neighbour generates more per person than in 2019 (+7% to +13%). The World Bank still
reports 100% access to electricity in Lebanon throughout.

![Dashboard](docs/dashboard.png)

## Sources

| Source | Type | Access | Volume | Updates | Terms |
|---|---|---|---|---|---|
| [Our World in Data energy dataset](https://github.com/owid/energy-data) | File (CSV on GitHub) | Download with `requests`, retries, UTF-8 and column checks | 23,377 rows x 130 columns, 9 MB | Several times a year | CC BY 4.0 |
| [World Bank Indicators API v2](https://datahelpdesk.worldbank.org/knowledgebase/articles/889392) | API (REST, JSON) | Paginated (`page`, `per_page=50`), backoff on 429/5xx, 0.5 s pause | 390 records (3 indicators x 5 countries x 26 years), 9 pages | Several times a year | CC BY 4.0 |

Indicators: `SP.POP.TOTL` (population), `EG.ELC.ACCS.ZS` (access to electricity, %),
`NY.GDP.MKTP.KD.ZG` (GDP growth, %). No API key is needed for either source.

## How to run (from a fresh clone)

Requires Python 3.10 to 3.14.

```bash
git clone <this repository> && cd <repository>
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # optional: no secret is needed; Windows: copy .env.example .env

python run_pipeline.py          # extract both sources, stage, test, join, load
python dashboard/app.py         # then open http://127.0.0.1:8050
python -m pytest                # 17 unit tests
```

Options of `run_pipeline.py`:

| Option | Effect |
|---|---|
| `--skip-extract` | rebuild staging and the warehouse from the raw layer already in `data/raw/` (no network) |
| `--verify-idempotency` | load the warehouse a second time and fail if any table changes |
| `--raw-dir`, `--db`, `--log-dir` | other locations (the CI runs on `tests/fixtures/raw`) |

Each run writes `logs/pipeline_<timestamp>.log` and appends one row to the `run_log` table.
Re-running is safe: the raw files and the manifest are replaced, never duplicated, and the
warehouse is replaced in a single transaction.

## Pipeline

![Architecture](docs/architecture.png)

| Phase | Where | What happens |
|---|---|---|
| Extract | `src/extract/` | `owid_energy.py` (file), `worldbank.py` (API), shared `http.py` (User-Agent, timeouts, retries, `Retry-After`), `manifest.py` (source, URL, time, records, sha256) |
| Stage | `src/transform/staging.py` | one staging table per source: rename, cast, trim and upper-case codes, placeholders to missing, remove duplicate versions |
| Test | `src/quality/checks.py`, `src/pipeline.py` | 20 data tests on every run, each with a severity (stop, quarantine, warn); failing rows go to `quarantine` with the reason |
| Join and rules | `src/transform/model.py`, `src/transform/rules.py` | left join on `(iso3, year)` with `validate="one_to_one"` and a row-count check; business rules BR-0 to BR-6 |
| Load | `src/load/schema.sql`, `src/load/warehouse.py` | star schema in DuckDB, replaced in one transaction, checksums logged |
| Serve | `dashboard/app.py` | Dash app reading the warehouse read-only: 4 charts, 4 filters, KPI tiles, data table |

Row accounting of a run (raw data of 14 November 2026):

| Source | Entered | Loaded | Quarantined | Out of scope |
|---|---|---|---|---|
| OWID energy | 23,377 | 128 country-years | 6,112 (no ISO3 code: aggregates such as "Middle East (EI)", historical entities) | 17,137 (other countries, years before 2000) |
| World Bank | 390 | 384 | 6 (Lebanon and Jordan 2025: no OWID row yet) | 0 |

## Data model

![Star schema](docs/star_schema.png)

`fact_generation` has one row per energy source, country and year (1,121 rows). The
companion fact `fact_country_year` (one row per country and year, 128 rows) holds the
totals and the World Bank indicators, which do not depend on the energy source. Both
share the conformed dimensions `dim_country` and `dim_year`.

## Business rules

| Rule | Definition |
|---|---|
| BR-0 Scope | Lebanon, Jordan, Egypt, Turkey, Cyprus; 2000 to 2025 |
| BR-1 Per person | kWh per person = TWh x 1e9 / World Bank population (OWID population as fallback, recorded in `population_source`) |
| BR-2 Change vs 2019 | % change of kWh per person against the same country's 2019 value |
| BR-3 Share | source TWh / total TWh x 100, recomputed so shares add up to 100 |
| BR-4 Solar gap fill | (solar - solar 2019) / (generation 2019 - generation) x 100, only when generation fell by more than 10% |
| BR-5 Period | before crisis (< 2019), crisis (2019 to 2021), after collapse (2022 and later) |
| BR-6 Category | fossil (coal, gas, oil), nuclear, renewable (hydro, solar, wind, bioenergy, other) |

## Extension: continuous integration

`.github/workflows/ci.yml` runs on every push and pull request: it installs the
requirements, runs the unit tests, then runs the pipeline twice on the committed fixtures
(`tests/fixtures/raw`, a 133-row OWID subset and the 9 World Bank pages) with
`--verify-idempotency`, and keeps the log as a build artifact.

## Repository layout

```
run_pipeline.py          one command: extract, stage, test, load
src/config.py            scope, paths, politeness settings (overridable in .env)
src/pipeline.py          the steps in order, data tests, row accounting, run log
src/extract/             http.py, manifest.py, owid_energy.py, worldbank.py
src/transform/           staging.py, rules.py, model.py
src/quality/checks.py    test helpers, severities, quarantine
src/load/                schema.sql, warehouse.py
dashboard/app.py         the Dash application
tests/                   pytest unit tests and fixtures
docs/                    diagrams, dashboard screenshots, report, slides
```

## Limitations

OWID reports generation measured by Ember and the Energy Institute. Lebanon's private
diesel generators, which supplied a large share of the electricity people actually used after 2021, are
largely outside these statistics, so "generation per person" measures the grid plus
estimated solar, not total consumption. See the report for details.

## Licence and attribution

Data: Our World in Data (CC BY 4.0) and the World Bank (CC BY 4.0).
