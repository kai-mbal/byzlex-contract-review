"""
Proves the coverage gate: the system cannot make a market comparison it lacks the evidence for.

The comparative-language test is the one that matters. If a thin clause type ever gets
"unusual" or "more aggressive than most" attached to it, a partner may repeat that claim to
a client on the strength of nine contracts. → D-015

Requires the database: `docker compose up -d`.
"""

import importlib.util
import os
import re
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


retrieval = _load("retrieval", "backend/app/services/retrieval.py")
build_index_a = _load("build_index_a", "backend/scripts/04_build_index_a.py")

# Words that rank a clause against the market. Only the "market" tier may imply them.
COMPARATIVE = re.compile(
    r"\b(unusual|typical|standard|common|uncommon|rare|most|aggressive|market)\b", re.IGNORECASE
)


@pytest.fixture(scope="module")
def conn():
    with psycopg.connect(build_index_a.connection_string()) as connection:
        yield connection


def test_tier_boundaries():
    assert retrieval.tier_for(0) == "insufficient"
    assert retrieval.tier_for(29) == "insufficient"
    assert retrieval.tier_for(30) == "limited"
    assert retrieval.tier_for(99) == "limited"
    assert retrieval.tier_for(100) == "market"


@pytest.mark.parametrize("tier", ["limited", "insufficient"])
def test_thin_tiers_cannot_use_comparative_language(tier):
    framing = retrieval.TIER_LANGUAGE[tier].format(n=9)
    assert not COMPARATIVE.search(framing), framing


def test_coverage_counts_contracts_not_clauses(conn):
    """Source Code Escrow: 49 clauses, but only 9 contracts. n must be 9."""
    n_clauses, n_contracts = conn.execute(
        "SELECT n_clauses, n_contracts FROM index_a_coverage WHERE clause_type = 'Source Code Escrow'"
    ).fetchone()

    assert n_contracts < n_clauses
    assert retrieval.tier_for(n_contracts) == "insufficient"


def test_coverage_table_matches_the_live_index(conn):
    """The coverage table must never disagree with the rows it describes."""
    stale = conn.execute(
        """
        SELECT c.clause_type FROM index_a_coverage c
        JOIN (SELECT clause_type, count(DISTINCT contract_id) AS n
              FROM index_a_clauses GROUP BY clause_type) live USING (clause_type)
        WHERE c.n_contracts <> live.n
        """
    ).fetchall()
    total = conn.execute("SELECT count(*) FROM index_a_coverage").fetchone()[0]

    assert stale == []
    assert total == 37


def test_query_model_matches_index_model():
    """A query embedded by a different model than the index makes every distance meaningless."""
    assert retrieval.MODEL_NAME == build_index_a.MODEL_NAME


def test_thin_type_returns_neighbours_but_forbids_comparison():
    result = retrieval.retrieve_comparables(
        "Licensor shall deposit the source code with an escrow agent.", "Source Code Escrow"
    )

    assert result.tier == "insufficient"
    assert result.can_compare is False
    assert len(result.neighbours) == 5  # examples are still shown, only the claim is withheld


def test_unknown_clause_type_is_zero_evidence_not_a_crash():
    result = retrieval.retrieve_comparables("Some text.", "Not A Real Clause Type")

    assert result.n_contracts == 0
    assert result.tier == "insufficient"
    assert result.neighbours == []
