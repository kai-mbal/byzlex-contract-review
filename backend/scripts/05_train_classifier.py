"""
Trains the clause-type classifier -- pipeline step 4 -- and scores it on the validation split.

WHAT IT DOES, IN ONE SENTENCE
    Given the text of a clause, predict which of CUAD's 37 clause types it is
    ("Governing Law", "Cap On Liability", ...).

WHY MULTI-LABEL
    One clause can legitimately be more than one type. A sentence that caps most liability
    but carves out fraud is tagged both "Cap On Liability" and "Uncapped Liability". So the
    model answers 37 yes/no questions per clause instead of picking a single type.

HOW TO READ THIS FILE
    Top to bottom. It runs in five steps, each marked with a STEP banner:
        1. Load clauses          (train + validation only -- the test split stays sealed, D-006)
        2. Turn labels into a grid of 0s and 1s
        3. Train three models, simplest first
        4. Score each on validation
        5. Save the results, stamped with the split manifest's hash

THE THREE MODELS, AND WHY THREE
    Each must beat the one before it, or it hasn't earned its complexity.
        majority   -- always guesses the most common type. The floor. Learns nothing.
        tfidf      -- counts which words appear, weighted by how distinctive they are.
        embeddings -- the same meaning-vectors Index A uses (mpnet), so it can match
                      clauses that share meaning but not words.
    Both real models use logistic regression: a simple, fast classifier that learns one
    weight per feature and is easy to inspect.

CLASS IMBALANCE -- THE FIX THAT MATTERS
    Each type's yes/no classifier sees a handful of "yes" examples against thousands of
    "no" (Most Favored Nation: 26 vs ~6,100). Left alone it learns that "no" is almost
    always right and never clears the 50% confidence bar for rare types. class_weight=
    "balanced" makes the few "yes" examples count as much, in total, as all the "no"s.
    First run without it: 9 of 37 types scored F1 = 0. See CLASSIFIER below.

THE SCORE: MACRO-F1
    F1 balances two failure modes: missing a clause that is there, and flagging one that
    isn't. "Macro" averages F1 across all 37 types equally, so a type backed by 9 contracts
    counts as much as one backed by 300. A model can't look good by only learning the
    common types.

CAVEAT -- THIS IS A BEST CASE
    These clauses were cut out of contracts by attorneys. A real uploaded contract must be
    split into clauses first (pipeline step 2, not built yet), and will score lower.

Run:  python3 backend/scripts/05_train_classifier.py      (~2-3 minutes on CPU)
"""

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.multiclass import OneVsRestClassifier
from sklearn.preprocessing import MultiLabelBinarizer

REPO_ROOT = Path(__file__).resolve().parents[2]
CLAUSES_DIR = REPO_ROOT / "data" / "clauses"
MANIFEST = REPO_ROOT / "data" / "splits" / "manifest_v1.json"
RESULTS = REPO_ROOT / "data" / "results" / "classifier_v1.json"

# Same model as Index A (04_build_index_a.py), so the two stay comparable.
EMBEDDING_MODEL = "sentence-transformers/all-mpnet-base-v2"

# The classifier both real models use. "balanced" corrects for class imbalance -- see the
# CLASS IMBALANCE note at the top. max_iter gives the solver enough steps to finish.
CLASSIFIER = dict(class_weight="balanced", max_iter=1000)


# ---------------------------------------------------------------------------------------
# STEP 1 -- Load clauses
# ---------------------------------------------------------------------------------------

def load_split(split: str) -> list[dict]:
    """
    Read one split and merge rows that are the same clause tagged with several types.

    The JSONL file has one row per (clause, type). Two rows with the same contract and the
    same text are one clause with two labels, so they become one example here.

    Example:
        rows in:  {"text": "X", "clause_type": "Cap On Liability"},
                  {"text": "X", "clause_type": "Uncapped Liability"}
        out:      {"text": "X", "types": ["Cap On Liability", "Uncapped Liability"]}
    """
    if split == "test":
        raise ValueError("D-006: the test split is touched once, for final evaluation only")

    merged = defaultdict(set)
    for line in (CLAUSES_DIR / f"{split}_clauses.jsonl").read_text().splitlines():
        row = json.loads(line)
        if row["split"] != split:
            raise ValueError(f"D-006 violation: {split} file contains a {row['split']} row")
        merged[(row["contract_id"], row["text"])].add(row["clause_type"])

    return [{"text": text, "types": sorted(types)} for (_, text), types in merged.items()]


# ---------------------------------------------------------------------------------------
# STEP 4 helper -- Score a set of predictions
# ---------------------------------------------------------------------------------------

def score(y_true: np.ndarray, y_pred: np.ndarray, type_names: list[str]) -> dict:
    """Macro-F1 across all types, plus F1 for each type so weak spots are visible."""
    per_type = f1_score(y_true, y_pred, average=None, zero_division=0)
    return {
        "macro_f1": round(float(f1_score(y_true, y_pred, average="macro", zero_division=0)), 3),
        "per_type_f1": {name: round(float(f), 3) for name, f in zip(type_names, per_type)},
    }


def main() -> None:
    # --- STEP 1: load --------------------------------------------------------------------
    train = load_split("train")
    val = load_split("validation")
    print(f"train: {len(train):,} clauses   validation: {len(val):,} clauses")

    # --- STEP 2: labels -> 0/1 grid -------------------------------------------------------
    # One row per clause, one column per clause type. A 1 means "this clause is this type".
    # Columns are fixed from the TRAINING split, so validation is scored on the same 37.
    binarizer = MultiLabelBinarizer()
    y_train = binarizer.fit_transform([c["types"] for c in train])
    y_val = binarizer.transform([c["types"] for c in val])
    type_names = list(binarizer.classes_)
    print(f"{len(type_names)} clause types")

    results = {}

    # --- STEP 3a: majority baseline -------------------------------------------------------
    # Find the single most common type in training and predict it for every clause.
    most_common = int(y_train.sum(axis=0).argmax())
    y_pred = np.zeros_like(y_val)
    y_pred[:, most_common] = 1
    results["majority"] = score(y_val, y_pred, type_names)
    print(f"majority    macro-F1 {results['majority']['macro_f1']}"
          f"   (always guesses '{type_names[most_common]}')")

    # --- STEP 3b: TF-IDF + logistic regression --------------------------------------------
    # TF-IDF turns each clause into a long list of word scores. "Escrow" scores high because
    # it is rare and specific, and "the" scores near zero because every clause has it.
    # ngram_range=(1, 2) also scores word pairs, so "not exceed" counts as its own feature.
    # The vectorizer learns its vocabulary from TRAINING text only, then applies it to validation.
    tfidf = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True)
    x_train = tfidf.fit_transform([c["text"] for c in train])
    x_val = tfidf.transform([c["text"] for c in val])

    # OneVsRest = 37 separate yes/no classifiers, one per clause type. That is what makes
    # this multi-label: each type is decided independently, so a clause can get several.
    model = OneVsRestClassifier(LogisticRegression(**CLASSIFIER))
    model.fit(x_train, y_train)
    results["tfidf"] = score(y_val, model.predict(x_val), type_names)
    print(f"tfidf       macro-F1 {results['tfidf']['macro_f1']}")

    # --- STEP 3c: embeddings + logistic regression ----------------------------------------
    # Same classifier, different input: each clause becomes 768 numbers capturing meaning,
    # from the model Index A uses. Slowest step -- every clause runs through the network.
    encoder = SentenceTransformer(EMBEDDING_MODEL)
    e_train = encoder.encode([c["text"] for c in train], batch_size=32,
                             show_progress_bar=True, normalize_embeddings=True)
    e_val = encoder.encode([c["text"] for c in val], batch_size=32,
                           show_progress_bar=True, normalize_embeddings=True)

    model = OneVsRestClassifier(LogisticRegression(**CLASSIFIER))
    model.fit(e_train, y_train)
    results["embeddings"] = score(y_val, model.predict(e_val), type_names)
    print(f"embeddings  macro-F1 {results['embeddings']['macro_f1']}")

    # --- STEP 5: save ---------------------------------------------------------------------
    # The manifest hash ties these numbers to the exact split that produced them. A score
    # without it can't be reproduced, so it can't be trusted. → DATA.md Part 4
    manifest = json.loads(MANIFEST.read_text())
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps({
        "splits_sha256": manifest["splits_sha256"],
        "evaluated_on": "validation",
        "n_train": len(train),
        "n_validation": len(val),
        "embedding_model": EMBEDDING_MODEL,
        "classifier": CLASSIFIER,
        "models": results,
    }, indent=2))
    print(f"saved -> {RESULTS.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
