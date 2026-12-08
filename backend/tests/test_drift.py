"""
Proves the drift check (D-030): the PSI arithmetic, the verdict thresholds, that too little data
says so instead of guessing, and that GET /drift reads the confidence counts analyses write to the
audit log. Uses the throwaway audit_log_test table, so the real log is untouched. No Claude calls.
"""

import uuid
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

from backend.app.main import app  # noqa: E402
from backend.app.services import audit, drift  # noqa: E402
from backend.app.services.classifier import band_counts  # noqa: E402
from backend.app.services.retrieval import _dsn  # noqa: E402

client = TestClient(app)
TEST_TABLE = "audit_log_test"
BASELINE = {"source": "test", "n_segments": 1000, "threshold": 0.7, "unrecognized_share": 0.8,
            "band_shares": [0.4, 0.2, 0.1, 0.05, 0.05, 0.0, 0.0, 0.05, 0.05, 0.1]}


@pytest.fixture
def fresh_table(monkeypatch):
    monkeypatch.setattr(audit, "TABLE", TEST_TABLE)
    audit._ready.discard(TEST_TABLE)
    with psycopg.connect(_dsn()) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {TEST_TABLE}")
    yield
    with psycopg.connect(_dsn()) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {TEST_TABLE}")


def _counts(n: int, shares: list[float]) -> list[int]:
    return [round(n * s) for s in shares]


def test_psi_is_zero_for_identical_and_grows_with_shift():
    assert drift.psi([0.5, 0.5], [0.5, 0.5]) == 0.0
    assert drift.psi([0.5, 0.5], [0.9, 0.1]) == 0.879
    assert drift.psi([0.5, 0.5], [0.5, 0.0]) > 1  # an emptied band is smoothed, not a crash


def test_band_counts_puts_each_probability_in_its_band():
    assert band_counts([0.05, 0.93, 0.97, 1.0, 0.7]) == [1, 0, 0, 0, 0, 0, 0, 1, 0, 3]


def test_verdicts_follow_the_psi_cutoffs():
    same = drift.assess(BASELINE, _counts(500, BASELINE["band_shares"]), 5)
    assert same["status"] == "stable" and same["psi"] < 0.1
    assert same["unrecognized_share"] == pytest.approx(0.8, abs=0.01)

    # Uploads the model is far less sure about: almost everything lands in the lowest band.
    unsure = drift.assess(BASELINE, _counts(500, [0.9, 0.05, 0.05, 0, 0, 0, 0, 0, 0, 0]), 5)
    assert unsure["status"] == "drift" and unsure["psi"] > 0.25


def test_too_few_clauses_is_reported_not_judged():
    result = drift.assess(BASELINE, _counts(50, BASELINE["band_shares"]), 1)
    assert result["status"] == "insufficient_data" and result["psi"] is None


def test_drift_endpoint_reads_counts_from_the_audit_log(fresh_table, monkeypatch, tmp_path):
    baseline_file = tmp_path / "baseline.json"
    baseline_file.write_text(__import__("json").dumps(BASELINE))
    monkeypatch.setattr(drift, "BASELINE_PATH", baseline_file)

    for _ in range(4):  # four analyses shaped like the baseline, 100 clauses each
        audit.append("analysis.created", str(uuid.uuid4()),
                     {"document_sha256": "ab" * 32, "confidence_bands": _counts(100, BASELINE["band_shares"])})
    audit.append("analysis.created", str(uuid.uuid4()), {"document_sha256": "cd" * 32})  # pre-D-030 row: skipped

    body = client.get("/drift?days=7").json()
    assert body["analyses"] == 4 and body["clauses"] == 400 and body["status"] == "stable"
    assert audit.verify_chain()["ok"]  # reading for drift never alters the chain


def test_drift_endpoint_without_baseline_is_503(monkeypatch, tmp_path):
    monkeypatch.setattr(drift, "BASELINE_PATH", tmp_path / "missing.json")
    response = client.get("/drift")
    assert response.status_code == 503 and "08_quality_check.py" in response.json()["detail"]
