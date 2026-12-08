"""Central configuration: scope of the question, paths and politeness settings.

Values can be overridden with environment variables (or a .env file, see .env.example).
No secret is needed: both sources are public and keyless.
"""
import os
from pathlib import Path

try:  # optional: read a local .env file if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parents[1]

RAW_DIR = Path(os.getenv("RAW_DIR", ROOT / "data" / "raw"))
DB_PATH = Path(os.getenv("DB_PATH", ROOT / "data" / "warehouse.duckdb"))
LOG_DIR = Path(os.getenv("LOG_DIR", ROOT / "logs"))

# Scope of the question: Lebanon and four neighbours, 2000 onwards.
COUNTRIES = {
    "LBN": "Lebanon",
    "JOR": "Jordan",
    "EGY": "Egypt",
    "TUR": "Turkey",
    "CYP": "Cyprus",
}
FOCUS_COUNTRY = "LBN"
START_YEAR = int(os.getenv("START_YEAR", "2000"))
END_YEAR = int(os.getenv("END_YEAR", "2025"))
BASELINE_YEAR = 2019  # last year before Lebanon's financial and electricity crisis

# Minimum number of country-years the pipeline must load (row-count test, severity stop).
MIN_COUNTRY_YEARS = int(os.getenv("MIN_COUNTRY_YEARS", "100"))

# Politeness: an honest User-Agent and a pause between API pages.
USER_AGENT = os.getenv(
    "USER_AGENT",
    "DSC620-student-project/1.0 (LAU data engineering course; Lebanon electricity pipeline)",
)
REQUEST_DELAY_SECONDS = float(os.getenv("REQUEST_DELAY_SECONDS", "0.5"))
