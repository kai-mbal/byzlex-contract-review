"""
Proves the clause segmenter (pipeline step 2) keeps clauses whole and never invents text.

The offset test is the one that matters: every clause must be an exact slice of the source.
If it ever isn't, a quote shown to an attorney could fail to appear in their own document.
"""

import importlib.util
import json
from pathlib import Path

import pytest

from backend.app.services.segmenter import segment

REPO_ROOT = Path(__file__).resolve().parents[2]
CUAD = REPO_ROOT / "data" / "CUADv1.json"


@pytest.fixture(scope="module")
def cuad_contracts():
    if not CUAD.exists():
        pytest.skip("CUAD not downloaded")
    return {c["title"]: c["paragraphs"][0]["context"] for c in json.loads(CUAD.read_text())["data"]}


def test_every_clause_is_an_exact_slice_of_the_source(cuad_contracts):
    for text in cuad_contracts.values():
        for clause in segment(text):
            assert text[clause.char_start:clause.char_end] == clause.text


def test_cross_references_do_not_start_a_new_clause():
    text = ("3.1 Licensee shall pay royalties as set out under Section 4.2 of this Agreement, "
            "subject to the limits in Sections 5.1 and 5.2 Above. 3.2 Payment is due within thirty days.")
    clauses = segment(text)
    assert [c.text[:3] for c in clauses] == ["3.1", "3.2"]


def test_amounts_are_not_section_numbers():
    text = ("4.1 Licensee shall pay an upfront fee of 2.5 million dollars upon signing. "
            "The fee is non-refundable in all events. 4.2 Royalties accrue on Net Sales thereafter.")
    assert len(segment(text)) == 2


def test_headings_attach_to_the_clause_they_introduce():
    text = ("The parties agree as follows: 1. BACKGROUND 1.1 JHU owns all rights in the invention "
            "described here. 1.2 Company wishes to license the invention on these terms.")
    clauses = segment(text)
    assert not any(c.text.strip() == "1. BACKGROUND" for c in clauses)
    assert all(c.word_count >= 6 for c in clauses)


def test_line_broken_pdf_text_splits_at_line_starts():
    text = ("ARTICLE 2\nGRANT OF LICENSE\n2.1 Licensor grants Licensee a non-exclusive license\n"
            "under the Patent Rights to make and sell Licensed Products.\n"
            "2.2 Licensor reserves all rights not expressly granted in this Agreement.\n")
    clauses = segment(text)
    assert len(clauses) == 2
    assert clauses[1].text.startswith("2.2")


def test_unnumbered_contract_falls_back_to_paragraphs():
    text = "\n\n".join(f"Paragraph {w} sets out an obligation of the parties to this deal." for w in "abcd")
    assert len(segment(text)) == 4


def test_beats_structure_blind_baseline_on_validation(cuad_contracts):
    """95.7% vs 39.0% on 2026-10-15. A drop below 90% means a rule change broke real contracts."""
    spec = importlib.util.spec_from_file_location("ev", REPO_ROOT / "backend/scripts/06_eval_segmenter.py")
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)
    ours = ev.evaluate("validation", cuad_contracts)
    baseline = ev.evaluate("validation", cuad_contracts, ev.fixed_windows)
    assert ours["contained"] >= 0.90
    assert ours["contained"] - baseline["contained"] >= 0.40
