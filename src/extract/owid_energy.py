"""Source 1 (file): the Our World in Data energy dataset, one CSV hosted on GitHub.

The file is downloaded with code, checked (UTF-8, expected columns, parsable as CSV)
and saved byte for byte in data/raw/. Re-running overwrites the same file name, so the
raw layer never holds two copies. Licence: CC BY 4.0, attribution to Our World in Data.
"""
import csv
import io
import logging
from datetime import datetime, timezone
from pathlib import Path

from src.extract import manifest
from src.extract.http import ExtractionError, get_with_retry

log = logging.getLogger(__name__)

SOURCE = "owid_energy"
URL = "https://raw.githubusercontent.com/owid/energy-data/master/owid-energy-data.csv"
FILE_NAME = "owid_energy_data.csv"
REQUIRED_COLUMNS = {
    "country", "year", "iso_code", "population", "electricity_generation",
    "per_capita_electricity", "coal_electricity", "gas_electricity", "oil_electricity",
    "nuclear_electricity", "hydro_electricity", "solar_electricity", "wind_electricity",
    "biofuel_electricity", "other_renewable_exc_biofuel_electricity",
}


def validate_csv(content: bytes) -> int:
    """Check encoding and format; return the number of data records."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ExtractionError(f"{SOURCE}: file is not valid UTF-8 ({exc})") from exc
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header:
        raise ExtractionError(f"{SOURCE}: empty file")
    missing = REQUIRED_COLUMNS - set(header)
    if missing:
        raise ExtractionError(f"{SOURCE}: expected columns are missing: {sorted(missing)}")
    return sum(1 for _ in reader)


def extract(raw_dir, session=None):
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    previous = manifest.get_entry(raw_dir, SOURCE)

    log.info("%s: downloading %s", SOURCE, URL)
    response = get_with_retry(URL, session=session, timeout=120)
    records = validate_csv(response.content)

    out = raw_dir / FILE_NAME
    tmp = out.with_suffix(".part")
    tmp.write_bytes(response.content)  # untouched bytes
    tmp.replace(out)  # atomic swap: a failed download never leaves half a file

    checksum = manifest.sha256_of(out)
    if previous and previous.get("sha256") == checksum:
        log.info("%s: file unchanged since %s", SOURCE, previous["extracted_at"])
    entry = {
        "source": SOURCE,
        "type": "file (CSV)",
        "url": URL,
        "extracted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": [FILE_NAME],
        "records": records,
        "bytes": out.stat().st_size,
        "sha256": checksum,
    }
    manifest.write_entry(raw_dir, entry)
    log.info("%s: %d records saved to %s", SOURCE, records, out)
    return entry
