"""Proves quote verification drops fabricated quotes and tolerates only whitespace and case."""

from backend.app.schemas import RiskFlag
from backend.app.services.claude_service import verify_snippets

SOURCE = "9.2 Assignment: This Agreement is binding upon\nand shall inure to the benefit of JHU."


def risk(snippet):
    return RiskFlag(description="d", severity="low", category="other", source_snippet=snippet)


def test_fabricated_quote_is_dropped():
    kept, dropped = verify_snippets([risk("Company may assign freely")], SOURCE)
    assert kept == [] and dropped == 1


def test_line_break_and_case_differences_still_verify():
    kept, dropped = verify_snippets([risk("BINDING UPON  and shall inure")], SOURCE)
    assert len(kept) == 1 and dropped == 0


def test_empty_quote_is_dropped():
    assert verify_snippets([risk("  ")], SOURCE) == ([], 1)
