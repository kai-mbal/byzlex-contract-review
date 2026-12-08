"""
Proves attach_risks() pins each verified AI risk to the right clause, and refuses to guess
when the quote is ambiguous (D-023). No database or model needed.
"""

from backend.app.schemas import ClauseResult, RiskFlag
from backend.app.services.clause_pipeline import attach_risks

TEXT = ("2.1 Licensor grants Licensee an exclusive license in all fields.\n\n"
        "3.1 Licensee shall pay a royalty of one percent (1%) of\n   Net Sales.\n\n"
        "3.2 Royalties are due within ninety days. Net Sales are defined in Section 1.")


def _clauses():
    out, start = [], 0
    for i, part in enumerate(TEXT.split("\n\n")):
        start = TEXT.index(part, start)
        out.append(ClauseResult(index=i, text=part, char_start=start, char_end=start + len(part),
                                types=[], market=None, status="checked"))
    return out


def _risk(snippet, clause_index=None):
    return RiskFlag(description="d", severity="high", category="other",
                    source_snippet=snippet, clause_index=clause_index)


def test_quote_is_pinned_to_its_clause_and_flags_it():
    clauses, risk = _clauses(), _risk("ROYALTY of one percent (1%) of Net Sales")  # case + line break differ
    attach_risks(clauses, [risk], TEXT)
    assert risk.clause_index == 1
    assert [c.status for c in clauses] == ["checked", "flagged", "checked"]


def test_quote_appearing_twice_is_not_guessed():
    clauses, risk = _clauses(), _risk("Net Sales")
    attach_risks(clauses, [risk], TEXT)
    assert risk.clause_index is None
    assert all(c.status == "checked" for c in clauses)


def test_quote_crossing_a_clause_boundary_stays_general():
    clauses, risk = _clauses(), _risk("all fields. 3.1 Licensee shall pay")
    attach_risks(clauses, [risk], TEXT)
    assert risk.clause_index is None


def test_clause_index_from_claude_is_discarded():
    """Claude's JSON could include clause_index, but only our own matching may set it."""
    clauses, risk = _clauses(), _risk("this quote is nowhere", clause_index=2)
    attach_risks(clauses, [risk], TEXT)
    assert risk.clause_index is None
    assert clauses[2].status == "checked"
