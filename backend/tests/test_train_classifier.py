"""
Proves the clause classifier respects D-006 and actually learned something.

Reads the saved results rather than retraining (training takes minutes). Rerun
05_train_classifier.py after any change to the script, or these check stale numbers --
the manifest-hash test catches the case where the split itself changed.
"""

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

_spec = importlib.util.spec_from_file_location(
    "train_classifier", REPO_ROOT / "backend" / "scripts" / "05_train_classifier.py"
)
train_classifier = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(train_classifier)


@pytest.fixture(scope="module")
def results():
    return json.loads(train_classifier.RESULTS.read_text())


def test_test_split_is_sealed():
    with pytest.raises(ValueError, match="D-006"):
        train_classifier.load_split("test")


def test_multi_label_clauses_are_merged_not_duplicated():
    """A clause tagged with two types is one example with two labels, not two examples."""
    train = train_classifier.load_split("train")

    raw_rows = len((train_classifier.CLAUSES_DIR / "train_clauses.jsonl").read_text().splitlines())

    assert any(len(c["types"]) > 1 for c in train)
    assert len(train) < raw_rows  # merging happened: fewer examples than (clause, type) rows


def test_results_match_the_current_split(results):
    """A score from a different split is not a score for this one."""
    manifest = json.loads(train_classifier.MANIFEST.read_text())
    assert results["splits_sha256"] == manifest["splits_sha256"]
    assert results["evaluated_on"] == "validation"


def test_real_models_beat_the_baseline(results):
    floor = results["models"]["majority"]["macro_f1"]
    assert results["models"]["tfidf"]["macro_f1"] > floor + 0.3
    assert results["models"]["embeddings"]["macro_f1"] > floor + 0.3


def test_no_clause_type_is_ignored_entirely(results):
    """The class-imbalance regression: before class_weight='balanced', 9 types scored 0."""
    per_type = results["models"]["tfidf"]["per_type_f1"]
    assert min(per_type.values()) > 0
