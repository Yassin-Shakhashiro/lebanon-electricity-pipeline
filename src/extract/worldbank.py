"""Source 2 (API): World Bank Indicators API v2, JSON, no key.

For each indicator the extractor walks every page (page / per_page / pages), saves each
response untouched as data/raw/worldbank_<indicator>_p<n>.json, waits between requests,
checks the number of records against the API's own "total", and removes pages left over
from an older, longer run so that re-running replaces the data and never duplicates it.
Licence: CC BY 4.0, attribution to the World Bank.
"""
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from src import config
from src.extract import manifest
from src.extract.http import ExtractionError, get_with_retry

log = logging.getLogger(__name__)

BASE = "https://api.worldbank.org/v2/country/{countries}/indicator/{indicator}"
INDICATORS = {
    "SP.POP.TOTL": "population",
    "EG.ELC.ACCS.ZS": "electricity_access_pct",
    "NY.GDP.MKTP.KD.ZG": "gdp_growth_pct",
}
PER_PAGE = 50
PAGE_RE = re.compile(r"_p(\d+)\.json$")


def source_name(indicator):
    return f"worldbank_{indicator}"


def parse_page(text):
    """Return (meta, rows) or raise if the API answered with an error message."""
    payload = json.loads(text)
    if isinstance(payload, list) and payload and "message" in payload[0]:
        raise ExtractionError(f"World Bank API error: {payload[0]['message']}")
    if not isinstance(payload, list) or len(payload) != 2:
        raise ExtractionError("World Bank API: unexpected response shape")
    meta, rows = payload
    return meta, rows or []


def fetch_indicator(indicator, raw_dir, *, countries=None, start=None, end=None,
                    session=None, sleep=time.sleep):
    raw_dir = Path(raw_dir)
    countries = countries or list(config.COUNTRIES)
    start = start or config.START_YEAR
    end = end or config.END_YEAR
    url = BASE.format(countries=";".join(countries), indicator=indicator)

    page, pages, total, records, files = 1, 1, None, 0, []
    while page <= pages:
        params = {"format": "json", "date": f"{start}:{end}", "per_page": PER_PAGE, "page": page}
        response = get_with_retry(url, params, session=session, sleep=sleep)
        meta, rows = parse_page(response.text)
        pages, total = int(meta["pages"]), int(meta["total"])
        name = f"worldbank_{indicator}_p{page}.json"
        (raw_dir / name).write_text(response.text, encoding="utf-8")  # untouched response
        files.append(name)
        records += len(rows)
        log.info("%s: page %d/%d, %d records", indicator, page, pages, len(rows))
        page += 1
        if page <= pages:
            sleep(config.REQUEST_DELAY_SECONDS)  # be polite between pages

    if total is not None and records != total:
        raise ExtractionError(f"{indicator}: received {records} records, API announced {total}")

    for old in raw_dir.glob(f"worldbank_{indicator}_p*.json"):  # stale pages of a longer run
        match = PAGE_RE.search(old.name)
        if match and int(match.group(1)) > pages:
            old.unlink()

    entry = {
        "source": source_name(indicator),
        "type": "API (REST, JSON)",
        "url": url,
        "params": {"date": f"{start}:{end}", "per_page": PER_PAGE},
        "extracted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": files,
        "pages": pages,
        "records": records,
    }
    manifest.write_entry(raw_dir, entry)
    return entry


def extract(raw_dir, session=None, sleep=time.sleep):
    Path(raw_dir).mkdir(parents=True, exist_ok=True)
    entries = []
    for indicator in INDICATORS:
        entries.append(fetch_indicator(indicator, raw_dir, session=session, sleep=sleep))
        sleep(config.REQUEST_DELAY_SECONDS)
    log.info("worldbank: %d records over %d indicators",
             sum(e["records"] for e in entries), len(entries))
    return entries
