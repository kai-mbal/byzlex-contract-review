"""
Builds Index A -- the market-baseline retrieval index -- from the CUAD training split.

Why this exists: to answer "how does the market write this clause?" the system needs a
searchable body of real clause language. Index A is that body. It grounds the
*explanation* Claude produces. It never produces the risk score. → D-013

D-006 is enforced here twice: this script reads only train_clauses.jsonl, and it refuses
to run if any row it is about to insert belongs to the validation or test split. A test
contract reachable from this index would inflate every offline metric invisibly.

Run:  docker compose up -d && python3 backend/scripts/04_build_index_a.py
"""

import json
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from pgvector.psycopg import register_vector
from sentence_transformers import SentenceTransformer

REPO_ROOT = Path(__file__).resolve().parents[2]
CLAUSES = REPO_ROOT / "data" / "clauses" / "train_clauses.jsonl"

# 768 dimensions, ~420MB, runs on CPU. Chosen over the smaller MiniLM because legal
# language leans on precise distinctions ("shall" vs "may", carve-outs) that a 384-dim
# model blurs. Still $0 and local. → D-005
MODEL_NAME = "sentence-transformers/all-mpnet-base-v2"
EMBEDDING_DIM = 768

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS index_a_clauses (
    clause_id    TEXT PRIMARY KEY,
    contract_id  TEXT NOT NULL,
    clause_type  TEXT NOT NULL,
    split        TEXT NOT NULL CHECK (split = 'train'),
    text         TEXT NOT NULL,
    char_start   INTEGER NOT NULL,
    char_end     INTEGER NOT NULL,
    word_count   INTEGER NOT NULL,
    embedding    vector(768) NOT NULL
);

CREATE INDEX IF NOT EXISTS index_a_clause_type_idx ON index_a_clauses (clause_type);
"""

# Approximate-nearest-neighbour index. Built AFTER the rows are inserted, because it
# clusters the vectors it can see -- building it on an empty table produces a useless one.
ANN_INDEX = """
CREATE INDEX IF NOT EXISTS index_a_embedding_idx
    ON index_a_clauses USING hnsw (embedding vector_cosine_ops);
"""

# How much evidence backs each clause type. Counts contracts, not clauses: one contract's
# clauses share a drafter, so 49 escrow clauses from 9 contracts are 9 market examples.
# Recomputed on every build so it can never disagree with the index. → D-015
COVERAGE = """
CREATE TABLE IF NOT EXISTS index_a_coverage (
    clause_type  TEXT PRIMARY KEY,
    n_clauses    INTEGER NOT NULL,
    n_contracts  INTEGER NOT NULL
);

TRUNCATE index_a_coverage;

INSERT INTO index_a_coverage (clause_type, n_clauses, n_contracts)
SELECT clause_type, count(*), count(DISTINCT contract_id)
FROM index_a_clauses
GROUP BY clause_type;
"""


def connection_string() -> str:
    load_dotenv(REPO_ROOT / ".env")
    return (
        f"host=localhost port={os.environ.get('POSTGRES_PORT', '5433')} "
        f"dbname={os.environ['POSTGRES_DB']} user={os.environ['POSTGRES_USER']} "
        f"password={os.environ['POSTGRES_PASSWORD']}"
    )


def load_clauses(path: Path = CLAUSES) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line]

    leaked = {r["split"] for r in rows} - {"train"}
    if leaked:
        raise ValueError(f"D-006 violation: refusing to index rows from {leaked}")

    return rows


def main() -> None:
    rows = load_clauses()
    print(f"{len(rows):,} training clauses, {len({r['clause_type'] for r in rows})} types")

    model = SentenceTransformer(MODEL_NAME)
    embeddings = model.encode(
        [r["text"] for r in rows],
        batch_size=32,
        show_progress_bar=True,
        normalize_embeddings=True,  # cosine distance is then just a dot product
    )

    with psycopg.connect(connection_string()) as conn:
        conn.execute(SCHEMA)
        register_vector(conn)

        with conn.cursor() as cur:
            cur.execute("TRUNCATE index_a_clauses")  # rebuild is idempotent
            with cur.copy(
                "COPY index_a_clauses (clause_id, contract_id, clause_type, split, "
                "text, char_start, char_end, word_count, embedding) FROM STDIN"
            ) as copy:
                for row, embedding in zip(rows, embeddings):
                    copy.write_row(
                        (
                            row["clause_id"], row["contract_id"], row["clause_type"],
                            row["split"], row["text"], row["char_start"],
                            row["char_end"], row["word_count"], embedding,
                        )
                    )

        conn.execute(ANN_INDEX)
        conn.execute(COVERAGE)
        conn.commit()

        count = conn.execute("SELECT count(*) FROM index_a_clauses").fetchone()[0]
        contracts = conn.execute("SELECT count(DISTINCT contract_id) FROM index_a_clauses").fetchone()[0]

    print(f"indexed {count:,} clauses from {contracts} contracts")


if __name__ == "__main__":
    main()
