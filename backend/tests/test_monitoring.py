"""
Proves what D-027 promises about monitoring: requests are counted under their path pattern (not
a per-analysis path), every response carries a request id, the JSON log line never carries a
filename, rejected uploads are counted by outcome, and Claude token usage is recorded.
No Claude calls: the one Claude test substitutes a fake response.
"""

import json
import logging
import uuid
from pathlib import Path
from types import SimpleNamespace

from dotenv import load_dotenv
from fastapi.testclient import TestClient

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

from backend.app.main import app  # noqa: E402
from backend.app.services import claude_service, monitoring  # noqa: E402

client = TestClient(app)


def _metric(name: str, **labels) -> float:
    from prometheus_client import REGISTRY
    return REGISTRY.get_sample_value(name, labels) or 0.0


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(monitoring.JsonFormatter().format(record))


def test_route_label_is_the_pattern_not_the_analysis_id():
    aid = str(uuid.uuid4())
    client.get(f"/analyses/{aid}/audit")
    body = client.get("/metrics").text
    assert 'route="/analyses/{analysis_id}/audit"' in body
    assert aid not in body


def test_every_response_has_a_request_id_and_hostile_ids_are_replaced():
    assert client.get("/health", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == "abc-123"
    replaced = client.get("/health", headers={"X-Request-ID": 'x"}\n{"level":"FORGED'}).headers["X-Request-ID"]
    assert replaced != 'x"}\n{"level":"FORGED' and len(replaced) == 32


def test_log_line_is_json_and_never_carries_the_filename():
    capture = _Capture()
    logging.getLogger("byzlex").addHandler(capture)
    try:
        client.post("/analyze", files={"file": ("Acme_v_Smith_settlement.pdf", b"not a pdf", "application/pdf")})
    finally:
        logging.getLogger("byzlex").removeHandler(capture)
    line = json.loads(capture.lines[-1])
    assert line["route"] == "/analyze" and line["status"] == 415 and "duration_ms" in line
    assert "Acme" not in capture.lines[-1]


def test_rejected_upload_is_counted_by_outcome():
    before = _metric("byzlex_analyses_total", outcome="rejected_input")
    client.post("/analyze", files={"file": ("x.txt", b"hello", "text/plain")})
    assert _metric("byzlex_analyses_total", outcome="rejected_input") == before + 1


def test_claude_tokens_and_outcome_are_recorded(monkeypatch):
    fake = SimpleNamespace(
        stop_reason="end_turn",
        content=[SimpleNamespace(type="text", text="[]")],
        usage=SimpleNamespace(input_tokens=1200, output_tokens=80, cache_read_input_tokens=1000,
                              cache_creation_input_tokens=0),
    )
    monkeypatch.setattr(claude_service, "_create", lambda *a: fake)
    before_in = _metric("byzlex_claude_tokens_total", kind="input")
    before_ok = _metric("byzlex_claude_calls_total", outcome="ok")
    assert claude_service._call_claude("doc", "instruction") == "[]"
    assert _metric("byzlex_claude_tokens_total", kind="input") == before_in + 1200
    assert _metric("byzlex_claude_calls_total", outcome="ok") == before_ok + 1


def test_ready_reports_each_dependency():
    r = client.get("/ready")
    body = r.json()
    assert set(body["checks"]) == {"postgres", "clause_model", "anthropic_key"}
    assert r.status_code == (200 if body["ready"] else 503)
    assert body["checks"]["postgres"] == "ok"  # Docker is up for this suite (test_index_a needs it too)
