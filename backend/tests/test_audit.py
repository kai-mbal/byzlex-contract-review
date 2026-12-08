"""
Proves the audit log is what D-026 says it is, against the real Postgres (Docker must be up):
the chain verifies, the database refuses edits, an edit made by bypassing that refusal is
still caught, and an attorney cannot sign off until every finding has a decision.

Runs on a throwaway table (audit_log_test), dropped afterwards. The real log is untouched.
No Claude calls: the `analysis.created` row is written directly, as analyze.py would.
"""

import uuid
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

from backend.app.main import app  # noqa: E402
from backend.app.services import audit  # noqa: E402
from backend.app.services.retrieval import _dsn  # noqa: E402

client = TestClient(app)
TEST_TABLE = "audit_log_test"


@pytest.fixture(autouse=True)
def fresh_table(monkeypatch):
    monkeypatch.setattr(audit, "TABLE", TEST_TABLE)
    audit._ready.discard(TEST_TABLE)
    with psycopg.connect(_dsn()) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {TEST_TABLE}")  # DROP is not blocked, see D-026
    yield
    with psycopg.connect(_dsn()) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {TEST_TABLE}")


def _new_analysis(finding_ids=("ai-0", "rule-c3-R05-0")) -> str:
    aid = str(uuid.uuid4())
    audit.append("analysis.created", aid, {"document_sha256": "ab" * 32, "finding_ids": list(finding_ids)})
    return aid


def _decide(aid, finding_id, decision="accept", **extra):
    return client.post(f"/analyses/{aid}/decisions",
                       json={"finding_id": finding_id, "decision": decision, "reviewer": "J. Doe", **extra})


def test_chain_links_and_verifies():
    aid = _new_analysis()
    _decide(aid, "ai-0")
    result = audit.verify_chain()
    assert result == {"ok": True, "rows": 2, "first_bad_id": None, "head_hash": result["head_hash"]}
    rows = audit.entries_for(aid)
    assert rows[0]["prev_hash"] == audit.GENESIS
    assert rows[1]["prev_hash"] == rows[0]["hash"]


def test_database_refuses_update_delete_and_truncate():
    _new_analysis()
    for statement in (f"UPDATE {TEST_TABLE} SET actor = 'someone else'",
                      f"DELETE FROM {TEST_TABLE}",
                      f"TRUNCATE {TEST_TABLE}"):
        with psycopg.connect(_dsn()) as conn:
            with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
                conn.execute(statement)


def test_edit_that_bypasses_the_trigger_is_still_detected():
    """The table owner can switch the trigger off. The hash chain is what catches that."""
    aid = _new_analysis()
    _decide(aid, "ai-0", "reject")
    with psycopg.connect(_dsn()) as conn:
        conn.execute(f"ALTER TABLE {TEST_TABLE} DISABLE TRIGGER USER")
        conn.execute(f"""UPDATE {TEST_TABLE} SET detail = jsonb_set(detail, '{{decision}}', '"accept"')
                         WHERE action = 'review.decided'""")
        conn.execute(f"ALTER TABLE {TEST_TABLE} ENABLE TRIGGER USER")
    result = audit.verify_chain()
    assert result["ok"] is False
    assert result["first_bad_id"] == audit.entries_for(aid)[1]["id"]


def test_signoff_is_refused_until_every_finding_has_a_decision():
    aid = _new_analysis()
    assert _decide(aid, "ai-0").status_code == 200

    early = client.post(f"/analyses/{aid}/signoff", json={"reviewer": "J. Doe"})
    assert early.status_code == 409 and "1 finding" in early.json()["detail"]

    assert _decide(aid, "rule-c3-R05-0", "edit", edited_text="Cap is market for this deal size.").status_code == 200
    done = client.post(f"/analyses/{aid}/signoff", json={"reviewer": "J. Doe"})
    assert done.status_code == 200
    assert done.json()["decisions"] == {"accept": 1, "edit": 1}

    # Signed off means closed: no further decisions, no second sign-off.
    assert _decide(aid, "ai-0", "reject").status_code == 409
    assert client.post(f"/analyses/{aid}/signoff", json={"reviewer": "J. Doe"}).status_code == 409


def test_boundaries_refuse_bad_input():
    aid = _new_analysis()
    assert _decide(aid, "ai-99").status_code == 422                     # not in this analysis
    assert _decide(aid, "ai-0", "edit").status_code == 422               # edit with no text
    assert _decide(str(uuid.uuid4()), "ai-0").status_code == 404         # unknown analysis
    assert _decide("not-a-uuid", "ai-0").status_code == 404
    assert len(audit.entries_for(aid)) == 1                              # nothing refused was logged


def test_reviewer_is_marked_unauthenticated_and_trail_is_readable():
    aid = _new_analysis()
    _decide(aid, "ai-0", note="Agreed, raise with client.")
    trail = client.get(f"/analyses/{aid}/audit").json()
    assert trail["signed_off"] is False
    assert trail["entries"][1]["actor"] == "reviewer:J. Doe (unauthenticated)"
    assert client.get("/audit/verify").json()["ok"] is True
