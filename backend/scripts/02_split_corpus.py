"""
Splits the CUAD corpus into train/validation/test *by contract* and writes a manifest
that every downstream consumer reads instead of computing its own split.

Why this exists (D-006): the XGBoost trainer and the pgvector index builder must agree
on which contracts are off-limits. If each computed its own split, a test contract could
land in the retrieval index -- every offline metric would improve, and the contamination
would stay invisible until a real unseen contract collapsed the quality in front of a
partner.

Run:  python3 backend/scripts/02_split_corpus.py
Out:  data/splits/manifest_v1.json
"""

import hashlib
import json
import random
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = REPO_ROOT / "data" / "CUADv1.json"
MANIFEST = REPO_ROOT / "data" / "splits" / "manifest_v1.json"

SEED = 42
TRAIN_SHARE = 0.70
VALIDATION_SHARE = 0.15
# Test takes the remainder rather than its own percentage, so the three counts always
# sum to the total no matter how the float arithmetic rounds.


def load_contract_ids(source: Path = SOURCE) -> list[str]:
    """Return the 510 CUAD contract identifiers -- the `title` of each entry in `data`."""
    corpus = json.loads(source.read_text())
    ids = [contract["title"] for contract in corpus["data"]]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{source.name} contains duplicate contract titles")
    return ids


def split_contract_ids(contract_ids: list[str], seed: int = SEED) -> dict[str, list[str]]:
    """Divide contract IDs into three disjoint splits, reproducibly.

    Splitting is by contract, never by clause. Clauses from one contract share drafting
    style, defined terms, and party names, so a clause-level split leaks the same
    document across train and test through a different door, with the same result.

    Example:
        >>> ids = ["c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8", "c9", "c10"]
        >>> result = split_contract_ids(ids, seed=42)
        >>> [len(result[k]) for k in ("train", "validation", "test")]
        [7, 1, 2]
        >>> sorted(sum(result.values(), [])) == sorted(ids)
        True
    """
    shuffled = sorted(contract_ids)  # sort first so the caller's ordering can't change the result
    random.Random(seed).shuffle(shuffled)

    total = len(shuffled)
    n_train = int(total * TRAIN_SHARE)
    n_validation = int(total * VALIDATION_SHARE)

    return {
        "train": shuffled[:n_train],
        "validation": shuffled[n_train : n_train + n_validation],
        "test": shuffled[n_train + n_validation :],
    }


def verify(splits: dict[str, list[str]], expected_total: int) -> None:
    """Raise if the splits overlap or lose a contract. The D-006 guarantee, enforced."""
    train, validation, test = (set(splits[k]) for k in ("train", "validation", "test"))

    for a_name, a, b_name, b in [
        ("train", train, "validation", validation),
        ("train", train, "test", test),
        ("validation", validation, "test", test),
    ]:
        if a & b:
            raise ValueError(f"{a_name} and {b_name} share {len(a & b)} contracts")

    if len(train | validation | test) != expected_total:
        raise ValueError(f"splits cover {len(train | validation | test)} of {expected_total} contracts")


def build_manifest(splits: dict[str, list[str]], seed: int, source: Path) -> dict:
    """Assemble the manifest, including hashes that let a future run prove it matches."""
    return {
        "version": 1,
        "created": date.today().isoformat(),
        "seed": seed,
        "shares": {"train": TRAIN_SHARE, "validation": VALIDATION_SHARE, "test": "remainder"},
        "source_file": source.name,
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "splits_sha256": hashlib.sha256(json.dumps(splits, sort_keys=True).encode()).hexdigest(),
        "counts": {name: len(ids) for name, ids in splits.items()},
        "splits": splits,
    }


def main() -> None:
    contract_ids = load_contract_ids(SOURCE)
    splits = split_contract_ids(contract_ids, SEED)
    verify(splits, expected_total=len(contract_ids))

    manifest = build_manifest(splits, SEED, SOURCE)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=2))

    print(f"{len(contract_ids)} contracts -> {manifest['counts']}")
    print(f"splits_sha256 {manifest['splits_sha256']}")
    print(f"wrote {MANIFEST.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
