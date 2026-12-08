"""
Proves the D-006 corpus-separation guarantee before anything depends on it.

If these fail, do not build the retrieval index and do not trust any metric: a test
contract may be reachable from the index, which inflates every offline number while
looking perfectly healthy.
"""

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# The script's filename starts with a digit, which is not a valid Python module name,
# so it is loaded by path rather than with a plain `import`.
_spec = importlib.util.spec_from_file_location(
    "split_corpus", REPO_ROOT / "backend" / "scripts" / "02_split_corpus.py"
)
split_corpus = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(split_corpus)


def test_splits_never_intersect():
    """The guarantee itself: no contract appears in more than one split."""
    splits = split_corpus.split_contract_ids(split_corpus.load_contract_ids())
    train, validation, test = (set(splits[k]) for k in ("train", "validation", "test"))

    assert train & validation == set()
    assert train & test == set()
    assert validation & test == set()


def test_no_contract_is_lost():
    ids = split_corpus.load_contract_ids()
    splits = split_corpus.split_contract_ids(ids)

    assert sorted(sum(splits.values(), [])) == sorted(ids)
    assert sum(len(v) for v in splits.values()) == 510


def test_same_seed_gives_the_same_split():
    """Reproducibility. Without this, no metric can be defended six months from now."""
    ids = split_corpus.load_contract_ids()

    assert split_corpus.split_contract_ids(ids, seed=42) == split_corpus.split_contract_ids(ids, seed=42)
    assert split_corpus.split_contract_ids(ids, seed=42) != split_corpus.split_contract_ids(ids, seed=7)


def test_caller_ordering_does_not_change_the_split():
    """Sorting before shuffling is what makes this true. It is easy to break by accident."""
    ids = split_corpus.load_contract_ids()

    assert split_corpus.split_contract_ids(ids) == split_corpus.split_contract_ids(list(reversed(ids)))


def test_the_index_builder_can_never_see_the_test_split():
    """Reads the manifest on disk -- the artifact the index builder will actually consume."""
    manifest = json.loads((REPO_ROOT / "data" / "splits" / "manifest_v1.json").read_text())
    index_corpus = set(manifest["splits"]["train"])

    assert index_corpus & set(manifest["splits"]["test"]) == set()
    assert index_corpus & set(manifest["splits"]["validation"]) == set()
