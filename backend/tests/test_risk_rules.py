"""
Uses the firm playbook as the rules' test set: every "unacceptable" entry must trigger a
finding, and no "preferred" entry may trigger one. If the playbook changes, these tests say
whether the rules still agree with it. → D-021
"""

import json

import pytest

from backend.app.services.playbook import PLAYBOOK_PATH
from backend.app.services.risk_rules import check_clause, check_missing

ENTRIES = json.loads(PLAYBOOK_PATH.read_text())["entries"]


@pytest.mark.parametrize("entry", [e for e in ENTRIES if e["position"] == "unacceptable"], ids=lambda e: e["id"])
def test_unacceptable_language_is_flagged(entry):
    findings = check_clause(entry["text"], 0, [entry["clause_type"]], entry["text"])
    assert findings, f"{entry['id']} is unacceptable to the firm but no rule fired"


@pytest.mark.parametrize("entry", [e for e in ENTRIES if e["position"] == "preferred"], ids=lambda e: e["id"])
def test_preferred_language_is_clean(entry):
    assert check_clause(entry["text"], 0, [entry["clause_type"]], entry["text"]) == []


def test_evidence_offsets_are_absolute():
    contract = "Preamble text. The license granted herein is perpetual and irrevocable."
    start = contract.index("The license")
    for f in check_clause(contract[start:], start, ["Irrevocable Or Perpetual License"], contract):
        assert contract[f["evidence_start"]:f["evidence_end"]] == f["evidence"]


def test_missing_audit_clause_is_flagged_as_not_detected():
    findings = check_missing({"Insurance", "Cap On Liability", "Governing Law", "Anti-Assignment"})
    assert [f["clause_type"] for f in findings] == ["Audit Rights"]
    assert "can miss clauses" in findings[0]["finding"]  # absence is never stated as fact


def test_pdf_line_breaks_do_not_hide_a_finding_and_evidence_stays_exact():
    contract = "5.2 Licensee may terminate this Agreement at any\n                 time without\n   notice."
    findings = check_clause(contract, 0, ["Termination For Convenience"], contract)
    assert any(f["rule_id"] == "R11" for f in findings)
    for f in findings:
        assert contract[f["evidence_start"]:f["evidence_end"]] == f["evidence"]
