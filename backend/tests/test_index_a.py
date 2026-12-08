"""
Proves Index A contains only training-split clauses, and that retrieval works.

The first test is the one that matters. If a validation or test contract is reachable
from this index, retrieval returns a near-identical clause for a held-out contract,
every offline metric improves, and the contamination is invisible until the tool meets
a contract nobody has seen. → D-006
"""

import json
import os
from pathlib import Path

import psycopg
import pytest
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")


@pytest.fixture(scope="module")
def conn():
    """One database connection shared by every test in this file."""
    dsn = (
        f"host=localhost port={os.environ.get('POSTGRES_PORT', '5433')} "
        f"dbname={os.environ['POSTGRES_DB']} user={os.environ['POSTGRES_USER']} "
        f"password={os.environ['POSTGRES_PASSWORD']}"
    )
    with psycopg.connect(dsn) as connection:
        yield connection


@pytest.fixture(scope="module")
def manifest():
    return json.loads((REPO_ROOT / "data" / "splits" / "manifest_v1.json").read_text())


def test_index_contains_no_held_out_contract(conn, manifest):
    """The D-006 guarantee, checked against the live index rather than a file."""
    indexed = {r[0] for r in conn.execute("SELECT DISTINCT contract_id FROM index_a_clauses")}

    assert indexed & set(manifest["splits"]["test"]) == set()
    assert indexed & set(manifest["splits"]["validation"]) == set()
    assert indexed <= set(manifest["splits"]["train"])


def test_every_row_is_marked_train(conn):
    splits = {r[0] for r in conn.execute("SELECT DISTINCT split FROM index_a_clauses")}
    assert splits == {"train"}


def test_index_is_populated(conn):
    count = conn.execute("SELECT count(*) FROM index_a_clauses").fetchone()[0]
    types = conn.execute("SELECT count(DISTINCT clause_type) FROM index_a_clauses").fetchone()[0]

    assert count > 6000
    assert types == 37


def test_metadata_types_were_excluded(conn):
    """Dates and party names are not clause language and must not dilute retrieval."""
    types = {r[0] for r in conn.execute("SELECT DISTINCT clause_type FROM index_a_clauses")}

    assert types & {"Document Name", "Parties", "Agreement Date", "Effective Date"} == set()


def test_similar_clauses_share_a_clause_type(conn):
    """A crude relevance check: the nearest neighbours of a governing-law clause should
    mostly also be governing-law clauses. If this fails, the embeddings are not working."""
    from pgvector.psycopg import register_vector

    register_vector(conn)
    probe = conn.execute(
        "SELECT embedding FROM index_a_clauses WHERE clause_type = 'Governing Law' LIMIT 1"
    ).fetchone()[0]

    neighbours = conn.execute(
        "SELECT clause_type FROM index_a_clauses ORDER BY embedding <=> %s LIMIT 10",
        (probe,),
    ).fetchall()

    assert sum(t == ("Governing Law",) for t in neighbours) >= 7
