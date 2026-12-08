"""HTTP helper shared by the extractors: honest User-Agent, timeouts, retries with backoff.

Retries happen on network errors and on status codes that mean "try again later"
(429 Too Many Requests and 5xx). A 429 or 503 with a Retry-After header is honoured.
Any other 4xx is a real error (bad URL, bad parameter) and is raised at once.
"""
import logging
import time

import requests

from src import config

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class ExtractionError(RuntimeError):
    """Raised when a source cannot be pulled after every retry."""


def _retry_after_seconds(response, default):
    value = response.headers.get("Retry-After") if response is not None else None
    if value and value.strip().isdigit():
        return min(int(value), 120)
    return default


def get_with_retry(url, params=None, *, session=None, retries=4, backoff=2.0,
                   timeout=60, sleep=time.sleep):
    """GET a URL and return the response; retry transient failures with exponential backoff."""
    session = session or requests.Session()
    headers = {"User-Agent": config.USER_AGENT}
    last_error = None
    for attempt in range(1, retries + 1):
        wait = backoff ** attempt
        try:
            response = session.get(url, params=params, headers=headers, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_error = exc
            log.warning("attempt %d/%d: network error on %s (%s)", attempt, retries, url, exc)
        else:
            if response.status_code < 400:
                return response
            if response.status_code not in RETRY_STATUS:
                raise ExtractionError(f"HTTP {response.status_code} for {response.url}")
            last_error = ExtractionError(f"HTTP {response.status_code} for {response.url}")
            wait = _retry_after_seconds(response, wait)
            log.warning("attempt %d/%d: HTTP %d on %s (rate limit or server error)",
                        attempt, retries, response.status_code, url)
        if attempt < retries:
            log.info("waiting %.1fs before retrying", wait)
            sleep(wait)
    raise ExtractionError(f"giving up on {url} after {retries} attempts: {last_error}")
