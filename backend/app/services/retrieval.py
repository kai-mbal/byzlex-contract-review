# retrieval.py [Python]
# What: Finds the market clauses most similar to a given clause, from Index A, and says how
#       much evidence stands behind that comparison.
# Why: Similarity search always returns *something*, even when only nine contracts back it.
#      The coverage gate makes the count travel with the neighbours, and fixes what the
#      system is allowed to say at each level of evidence. → D-015
# How it fits: Feeds pipeline step 7 (retrieval). Claude's explanation (step 8) receives a
#      Comparables object and may only use the wording its tier permits.

import os
from dataclasses import dataclass

import psycopg
from dotenv import load_dotenv
from pgvector.psycopg import register_vector

load_dotenv()

# Must match backend/scripts/04_build_index_a.py. A query embedded by a different model
# lands in a different space, and every distance becomes meaningless. A test enforces this.
MODEL_NAME = "sentence-transformers/all-mpnet-base-v2"

# Thresholds are distinct *contracts*, not clauses. → D-015
MARKET_MIN_CONTRACTS = 100
LIMITED_MIN_CONTRACTS = 30

# The only sentence each tier may use to frame a comparison. Only "market" is allowed to
# rank a clause against the market. The other two describe the evidence, never the clause.
TIER_LANGUAGE = {
    "market": "Compared against {n} contracts in the market reference set.",
    "limited": "Based on {n} comparable contracts, shown as examples only, not as a norm.",
    "insufficient": "Too few comparable contracts ({n}) to assess how this clause compares.",
}

_model = None  # loaded on first use, since the model is ~420MB and slow to load


@dataclass(frozen=True)
class Comparables:
    clause_type: str
    n_contracts: int
    tier: str            # "market" | "limited" | "insufficient"
    framing: str         # the TIER_LANGUAGE sentence, with n filled in
    neighbours: list[dict]

    @property
    def can_compare(self) -> bool:
        """Whether comparative claims ("unusual", "more aggressive than most") are permitted."""
        return self.tier == "market"


def tier_for(n_contracts: int) -> str:
    if n_contracts >= MARKET_MIN_CONTRACTS:
        return "market"
    if n_contracts >= LIMITED_MIN_CONTRACTS:
        return "limited"
    return "insufficient"


def _dsn() -> str:
    return (
        f"host=localhost port={os.environ.get('POSTGRES_PORT', '5433')} "
        f"dbname={os.environ['POSTGRES_DB']} user={os.environ['POSTGRES_USER']} "
        f"password={os.environ['POSTGRES_PASSWORD']}"
    )


def _embed(text: str):
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(MODEL_NAME)
    return _model.encode(text, normalize_embeddings=True)


def retrieve_comparables(text: str, clause_type: str, k: int = 5) -> Comparables:
    """
    Return the k most similar Index A clauses of the same type, plus the evidence count.

    Example: retrieve_comparables("Licensor shall deposit the source code...", "Source Code Escrow")
      -> Comparables(n_contracts=9, tier="insufficient", can_compare=False, neighbours=[...5 clauses])
    """
    with psycopg.connect(_dsn()) as conn:
        register_vector(conn)

        row = conn.execute(
            "SELECT n_contracts FROM index_a_coverage WHERE clause_type = %s", (clause_type,)
        ).fetchone()
        n = row[0] if row else 0  # a type absent from the index has zero evidence, not an error

        neighbours = [
            {"clause_id": r[0], "contract_id": r[1], "text": r[2], "similarity": round(1 - r[3], 3)}
            for r in conn.execute(
                "SELECT clause_id, contract_id, text, embedding <=> %s AS distance "
                "FROM index_a_clauses WHERE clause_type = %s ORDER BY distance LIMIT %s",
                (_embed(text), clause_type, k),
            )
        ]

    tier = tier_for(n)
    return Comparables(
        clause_type=clause_type,
        n_contracts=n,
        tier=tier,
        framing=TIER_LANGUAGE[tier].format(n=n),
        neighbours=neighbours,
    )
