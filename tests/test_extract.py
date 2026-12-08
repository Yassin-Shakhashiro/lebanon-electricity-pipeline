"""Extraction: retries, rate limits, pagination, error payloads, manifest without duplicates."""
import json

import pytest

from src.extract import manifest, owid_energy, worldbank
from src.extract.http import ExtractionError, get_with_retry


class FakeResponse:
    def __init__(self, status=200, text="", headers=None, url="http://x"):
        self.status_code, self.text, self.headers, self.url = status, text, headers or {}, url
        self.content = text.encode("utf-8")


class FakeSession:
    """Returns the queued responses in order and records every call."""

    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        return self.responses.pop(0)


def test_retry_on_rate_limit_then_success():
    session = FakeSession([FakeResponse(429, headers={"Retry-After": "3"}), FakeResponse(200, "ok")])
    waits = []
    r = get_with_retry("http://x", session=session, sleep=waits.append)
    assert r.text == "ok"
    assert waits == [3]  # Retry-After is honoured
    assert "DSC620" in session.calls[0]["headers"]["User-Agent"]  # honest User-Agent


def test_gives_up_after_retries_and_does_not_retry_client_errors():
    session = FakeSession([FakeResponse(503)] * 3)
    with pytest.raises(ExtractionError):
        get_with_retry("http://x", session=session, retries=3, sleep=lambda s: None)
    assert len(session.calls) == 3
    session = FakeSession([FakeResponse(404)])
    with pytest.raises(ExtractionError):
        get_with_retry("http://x", session=session, sleep=lambda s: None)
    assert len(session.calls) == 1  # a 404 is not retried


def _page(page, pages, rows, total):
    return json.dumps([{"page": page, "pages": pages, "per_page": 2, "total": total}, rows])


def test_worldbank_pagination_saves_every_page_and_removes_stale_pages(tmp_path):
    row = {"countryiso3code": "LBN", "date": "2020", "value": 1.0,
           "country": {"value": "Lebanon"}, "indicator": {"id": "SP.POP.TOTL", "value": "Pop"}}
    (tmp_path / "worldbank_SP.POP.TOTL_p3.json").write_text("old")  # left by a longer old run
    session = FakeSession([FakeResponse(200, _page(1, 2, [row, row], 3)),
                           FakeResponse(200, _page(2, 2, [row], 3))])
    entry = worldbank.fetch_indicator("SP.POP.TOTL", tmp_path, session=session,
                                      sleep=lambda s: None)
    assert entry["records"] == 3 and entry["pages"] == 2
    assert [c["params"]["page"] for c in session.calls] == [1, 2]
    assert sorted(p.name for p in tmp_path.glob("worldbank_*")) == [
        "worldbank_SP.POP.TOTL_p1.json", "worldbank_SP.POP.TOTL_p2.json"]


def test_worldbank_error_payload_is_raised():
    with pytest.raises(ExtractionError):
        worldbank.parse_page(json.dumps([{"message": [{"id": "120", "value": "Invalid value"}]}]))


def test_owid_validation_rejects_missing_columns_and_bad_encoding():
    with pytest.raises(ExtractionError):
        owid_energy.validate_csv(b"country,year\nLebanon,2020\n")
    with pytest.raises(ExtractionError):
        owid_energy.validate_csv("country\nLiban\xe9".encode("latin-1"))
    header = ",".join(sorted(owid_energy.REQUIRED_COLUMNS))
    assert owid_energy.validate_csv(f"{header}\n{','.join(['1'] * 15)}\n".encode()) == 1


def test_manifest_replaces_entries_instead_of_duplicating(tmp_path):
    manifest.write_entry(tmp_path, {"source": "a", "records": 1})
    manifest.write_entry(tmp_path, {"source": "a", "records": 2})
    entries = manifest.read_manifest(tmp_path)
    assert entries == [{"source": "a", "records": 2}]
