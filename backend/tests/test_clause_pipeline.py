"""
Proves the clause pipeline (segment → classify → market comparison) holds its two promises
on a real license agreement from the validation split:

  1. Every clause shown is an exact slice of the uploaded text. Nothing is paraphrased.
  2. A market comparison is only ever built on a type the model is reliable at.

Requires the database (`docker compose up -d`) and the trained model
(`python3 backend/scripts/07_train_segment_classifier.py`).
"""

import json
from pathlib import Path

import pytest

from backend.app.services import classifier
from backend.app.services.clause_pipeline import analyze_clauses

REPO_ROOT = Path(__file__).resolve().parents[2]
CUAD = REPO_ROOT / "data" / "CUADv1.json"
LICENSE = "VirtuosoSurgicalInc_20191227_1-A_EX1A-6 MAT CTRCT_11933379_EX1A-6 MAT CTRCT_License Agreement"


@pytest.fixture(scope="module")
def license_text():
    if not CUAD.exists() or not classifier.MODEL_PATH.exists():
        pytest.skip("CUAD or trained model missing")
    contracts = {c["title"]: c["paragraphs"][0]["context"] for c in json.loads(CUAD.read_text())["data"]}
    return contracts[LICENSE]


@pytest.fixture(scope="module")
def result(license_text):
    return analyze_clauses(license_text)


def test_clauses_are_exact_slices_of_the_upload(license_text, result):
    clauses, _, _ = result
    for c in clauses:
        assert license_text[c.char_start:c.char_end] == c.text


def test_market_comparison_only_on_reliable_types(result):
    clauses, _, _ = result
    for c in clauses:
        if c.market is None:
            assert not any(t.reliable for t in c.types)
        else:
            reliable = [t.clause_type for t in c.types if t.reliable]
            assert c.market.clause_type == reliable[0]


def test_finds_the_core_license_clauses(result):
    clauses, total, _ = result
    found = {t.clause_type for c in clauses for t in c.types}
    assert {"License Grant", "Governing Law", "Audit Rights", "Anti-Assignment"} <= found
    assert len(clauses) == total  # every clause is returned, typed or not → D-023
    assert any(c.status == "not_recognized" for c in clauses)  # boilerplate is not forced into a type


def test_status_says_what_ran(result):
    """A status may only claim what actually happened to the clause."""
    clauses, _, _ = result
    for c in clauses:
        if not c.types:
            assert c.status == "not_recognized" and not c.findings and c.market is None
        elif c.findings:
            assert c.status == "flagged"
        else:
            assert c.status in ("checked", "no_checks")


def test_every_finding_quotes_the_contract_exactly(license_text, result):
    clauses, _, _ = result
    for c in clauses:
        for f in c.findings:
            assert license_text[f.evidence_start:f.evidence_end] == f.evidence


def test_survival_clause_elsewhere_cancels_the_termination_finding(result):
    """6.2 lets Company terminate, and 6.4 preserves accrued royalties. R12 must not fire."""
    clauses, _, _ = result
    assert not any(f.rule_id == "R12" for c in clauses for f in c.findings)


def test_audit_cost_shift_in_records_clause_cancels_the_audit_finding(result):
    """9.1 grants the audit, and 4.6 shifts its cost to Company at a 5% error. R13 must not fire."""
    clauses, _, _ = result
    assert not any(f.rule_id == "R13" for c in clauses for f in c.findings)
