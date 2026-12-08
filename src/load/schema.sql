-- Star schema of the Lebanon electricity warehouse (DuckDB).
-- Relationships between facts and dimensions are enforced by the pipeline's
-- relationships tests (severity stop) before anything is loaded.

CREATE TABLE IF NOT EXISTS dim_country (
    country_key        INTEGER PRIMARY KEY,
    iso3               VARCHAR NOT NULL UNIQUE,
    country_name       VARCHAR NOT NULL,
    name_in_owid       VARCHAR,
    name_in_worldbank  VARCHAR,
    is_focus_country   BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_energy_source (
    source_key     INTEGER PRIMARY KEY,
    source_code    VARCHAR NOT NULL UNIQUE,
    source_name    VARCHAR NOT NULL,
    category       VARCHAR NOT NULL,          -- fossil | nuclear | renewable
    is_renewable   BOOLEAN NOT NULL,
    is_low_carbon  BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_year (
    year_key              INTEGER PRIMARY KEY,  -- the year itself (smart key)
    year                  INTEGER NOT NULL UNIQUE,
    decade                INTEGER NOT NULL,
    period                VARCHAR NOT NULL,     -- before crisis | crisis | after collapse
    years_since_baseline  INTEGER NOT NULL,
    is_baseline_year      BOOLEAN NOT NULL
);

-- Grain: one energy source, in one country, in one year.
CREATE TABLE IF NOT EXISTS fact_generation (
    country_key                INTEGER NOT NULL,
    year_key                   INTEGER NOT NULL,
    source_key                 INTEGER NOT NULL,
    generation_twh             DOUBLE  NOT NULL,
    share_of_generation_pct    DOUBLE,
    generation_per_capita_kwh  DOUBLE,
    PRIMARY KEY (country_key, year_key, source_key)
);

-- Grain: one country in one year (totals and World Bank indicators).
CREATE TABLE IF NOT EXISTS fact_country_year (
    country_key                INTEGER NOT NULL,
    year_key                   INTEGER NOT NULL,
    total_generation_twh       DOUBLE  NOT NULL,
    population                 DOUBLE,
    population_source          VARCHAR,
    generation_per_capita_kwh  DOUBLE,
    change_vs_baseline_pct     DOUBLE,
    solar_gap_fill_pct         DOUBLE,
    electricity_access_pct     DOUBLE,
    gdp_growth_pct             DOUBLE,
    PRIMARY KEY (country_key, year_key)
);

-- Rows set aside by the data tests, with the reason. Rebuilt on every run.
CREATE TABLE IF NOT EXISTS quarantine (
    source         VARCHAR NOT NULL,
    table_name     VARCHAR NOT NULL,
    record_key     VARCHAR NOT NULL,
    test_name      VARCHAR NOT NULL,
    severity       VARCHAR NOT NULL,
    reason         VARCHAR NOT NULL,
    record_json    VARCHAR NOT NULL,
    snapshot_date  VARCHAR
);

-- Results of the data tests of the latest run. Rebuilt on every run.
CREATE TABLE IF NOT EXISTS test_results (
    test_name    VARCHAR NOT NULL,
    table_name   VARCHAR NOT NULL,
    test_type    VARCHAR NOT NULL,
    severity     VARCHAR NOT NULL,
    failed_rows  INTEGER NOT NULL,
    status       VARCHAR NOT NULL,
    detail       VARCHAR
);

-- One row per pipeline run (append-only by design: it is the audit trail).
CREATE TABLE IF NOT EXISTS run_log (
    run_id            VARCHAR PRIMARY KEY,
    started_at        TIMESTAMP NOT NULL,
    finished_at       TIMESTAMP,
    status            VARCHAR NOT NULL,       -- success | failed
    mode              VARCHAR NOT NULL,       -- full | skip-extract
    rows_extracted    INTEGER,
    rows_loaded       INTEGER,
    rows_quarantined  INTEGER,
    message           VARCHAR
);
