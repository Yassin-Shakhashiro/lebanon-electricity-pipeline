"""Data tests that run on every pipeline run, with a severity and a quarantine table.

Severities (Week 5):
  stop        load nothing: raise StopPipeline, the run is logged as failed
  quarantine  set the failing rows aside with the reason, load the rest
  warn        load everything, log the problem and record it in test_results

Nothing is deleted silently: every row that leaves the flow is written to the
quarantine table with the test that caught it, the reason and the snapshot date.
"""
import json
import logging
import math
from dataclasses import asdict, dataclass

import pandas as pd

log = logging.getLogger(__name__)

SEVERITIES = ("stop", "quarantine", "warn")
QUARANTINE_COLUMNS = ["source", "table_name", "record_key", "test_name", "severity",
                      "reason", "record_json", "snapshot_date"]


class StopPipeline(RuntimeError):
    """A test with severity 'stop' failed: nothing is loaded."""


@dataclass
class TestResult:
    test_name: str
    table_name: str
    test_type: str
    severity: str
    failed_rows: int
    status: str
    detail: str


# ---------- row-level test helpers: each returns a boolean mask of FAILING rows ----------

def fails_not_null(df, cols):
    return df[cols].isna().any(axis=1)


def fails_range(df, col, low=None, high=None):
    """Missing values pass (not_null is a separate test); out-of-range values fail."""
    s = df[col]
    mask = pd.Series(False, index=df.index)
    if low is not None:
        mask |= s.notna() & (s < low)
    if high is not None:
        mask |= s.notna() & (s > high)
    return mask


def fails_accepted_values(df, col, accepted):
    return df[col].notna() & ~df[col].isin(list(accepted))


def fails_unique(df, cols):
    return df.duplicated(cols, keep=False)


def fails_relationship(child, child_col, parent, parent_col):
    return ~child[child_col].isin(parent[parent_col])


# ---------------------------------- the quality gate ----------------------------------

def _clean(value):
    if value is None or (isinstance(value, float) and math.isnan(value)) or value is pd.NA:
        return None
    if hasattr(value, "item"):  # numpy scalar
        return value.item()
    return value


def to_json(row):
    return json.dumps({k: _clean(v) for k, v in row.items()}, sort_keys=True, default=str)


class QualityGate:
    def __init__(self, snapshot_dates=None):
        self.results = []
        self._quarantine = []
        self.snapshot_dates = snapshot_dates or {}

    # row tests -------------------------------------------------------------------------
    def row_test(self, df, mask, *, name, table, test_type, severity, reason, source, key):
        """Apply one row-level test; return the rows that continue down the pipeline."""
        assert severity in SEVERITIES
        mask = mask.reindex(df.index, fill_value=False).astype(bool)
        failed = int(mask.sum())
        status = "pass" if failed == 0 else {"stop": "fail", "quarantine": "quarantined",
                                             "warn": "warn"}[severity]
        detail = f"{failed} of {len(df)} rows failed"
        self._record(TestResult(name, table, test_type, severity, failed, status, detail))
        if failed == 0:
            return df
        if severity == "stop":
            raise StopPipeline(f"{name}: {detail}")
        if severity == "warn":
            return df
        bad = df.loc[mask]
        reasons = reason.loc[bad.index] if isinstance(reason, pd.Series) else reason
        self._quarantine.append(pd.DataFrame({
            "source": source,
            "table_name": table,
            "record_key": bad[key].astype(str).agg("|".join, axis=1).values,
            "test_name": name,
            "severity": severity,
            "reason": reasons if isinstance(reasons, str) else reasons.values,
            "record_json": [to_json(r) for r in bad.to_dict("records")],
            "snapshot_date": self.snapshot_dates.get(source),
        }))
        return df.loc[~mask]

    # table tests -----------------------------------------------------------------------
    def table_test(self, ok, *, name, table, test_type, severity, detail, failed_rows=None):
        failed_rows = (0 if ok else 1) if failed_rows is None else failed_rows
        status = "pass" if ok else ("fail" if severity == "stop" else "warn")
        self._record(TestResult(name, table, test_type, severity, failed_rows, status, detail))
        if not ok and severity == "stop":
            raise StopPipeline(f"{name}: {detail}")
        return ok

    # outputs ---------------------------------------------------------------------------
    def _record(self, result):
        level = logging.INFO if result.status == "pass" else logging.WARNING
        log.log(level, "test %-38s [%-10s] %-11s %s", result.test_name, result.severity,
                result.status.upper(), result.detail)
        self.results.append(result)

    def quarantine_frame(self):
        if not self._quarantine:
            return pd.DataFrame(columns=QUARANTINE_COLUMNS)
        q = pd.concat(self._quarantine, ignore_index=True)[QUARANTINE_COLUMNS]
        return q.sort_values(["source", "test_name", "record_key"]).reset_index(drop=True)

    def results_frame(self):
        return pd.DataFrame([asdict(r) for r in self.results])

    def quarantined_count(self, source_prefix):
        q = self.quarantine_frame()
        return int(q["source"].str.startswith(source_prefix).sum())
