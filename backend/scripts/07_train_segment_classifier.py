"""
Trains the clause-type classifier the API actually uses -- on segmenter output, not on
attorney-cut spans -- and saves it for backend/app/services/classifier.py.

WHY A SECOND CLASSIFIER SCRIPT
    05_train_classifier.py trained on clauses an attorney cut out. Every one of them HAS a
    type. A real uploaded contract is mostly definitions, recitals and boilerplate that are
    none of the 37 types. A model that never saw "none of the above" labels everything.
    This script trains on what the API will really see: segments from step 2.

HOW SEGMENTS GET LABELS
    Each attorney span is assigned to the one segment that holds most of its characters.
    That segment gets the span's type. Segments with no span get no type -- the negatives
    05 never had.

THE SCORE
    Macro-F1 on validation segments, same as 05, plus each type's F1. The API uses per-type
    F1 to mark predictions from weak types as low reliability rather than hide the weakness.

THE THRESHOLD
    A type is predicted when the model's confidence clears a cutoff. 0.5 let through twice as
    many wrong labels as right ones on segments, so the cutoff with the best validation
    macro-F1 is chosen and saved with the model. Choosing it on validation makes validation
    slightly optimistic. The sealed test split gives the honest number. → D-019

Run:  python3 backend/scripts/07_train_segment_classifier.py      (~1 minute on CPU)
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, precision_score, recall_score
from sklearn.multiclass import OneVsRestClassifier
from sklearn.pipeline import make_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from backend.app.services.segmenter import segment  # noqa: E402

CUAD = REPO_ROOT / "data" / "CUADv1.json"
CLAUSES_DIR = REPO_ROOT / "data" / "clauses"
MANIFEST = REPO_ROOT / "data" / "splits" / "manifest_v1.json"
MODEL_OUT = REPO_ROOT / "data" / "models" / "clause_classifier_v1.joblib"
RESULTS = REPO_ROOT / "data" / "results" / "segment_classifier_v1.json"

CLASSIFIER = dict(class_weight="balanced", max_iter=1000)  # same as 05 → D-016
THRESHOLDS = [0.5, 0.6, 0.7, 0.8, 0.9]


def labeled_segments(split: str, contracts: dict[str, str]) -> list[dict]:
    """
    Segment every contract in a split and label each segment from the attorney spans.

    Example:
        segment 14 of a contract holds 90% of an attorney's "Governing Law" span
        -> {"text": "14.1 This Agreement shall be governed by...", "types": ["Governing Law"]}
        segment 3 (a definition) holds no span
        -> {"text": "1.3 \\"FDA\\" means ...", "types": []}
    """
    if split == "test":
        raise ValueError("D-006: the test split is touched once, for final evaluation only")

    spans = defaultdict(list)
    for line in (CLAUSES_DIR / f"{split}_clauses.jsonl").read_text().splitlines():
        row = json.loads(line)
        spans[row["contract_id"]].append(row)

    examples = []
    for contract_id, marked in spans.items():
        segments = segment(contracts[contract_id])
        types = [set() for _ in segments]
        for row in marked:
            overlaps = [min(row["char_end"], s.char_end) - max(row["char_start"], s.char_start)
                        for s in segments]
            types[int(np.argmax(overlaps))].add(row["clause_type"])
        examples += [{"text": s.text, "types": sorted(t)} for s, t in zip(segments, types)]
    return examples


def main() -> None:
    contracts = {c["title"]: c["paragraphs"][0]["context"] for c in json.loads(CUAD.read_text())["data"]}
    train = labeled_segments("train", contracts)
    val = labeled_segments("validation", contracts)
    type_names = sorted({t for e in train for t in e["types"]})
    print(f"train: {len(train):,} segments ({sum(not e['types'] for e in train):,} with no type)   "
          f"validation: {len(val):,}   {len(type_names)} types")

    def grid(examples):
        return np.array([[t in e["types"] for t in type_names] for e in examples], dtype=int)

    y_train, y_val = grid(train), grid(val)

    # Vectorizer and classifier saved together as one pipeline, so the API cannot pair a
    # model with the wrong vocabulary.
    model = make_pipeline(
        TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True),
        OneVsRestClassifier(LogisticRegression(**CLASSIFIER)),
    )
    model.fit([e["text"] for e in train], y_train)
    proba = model.predict_proba([e["text"] for e in val])

    sweep = {}
    for t in THRESHOLDS:
        y_pred = (proba >= t).astype(int)
        sweep[t] = {
            "macro_f1": round(float(f1_score(y_val, y_pred, average="macro", zero_division=0)), 3),
            "precision": round(float(precision_score(y_val, y_pred, average="micro", zero_division=0)), 3),
            "recall": round(float(recall_score(y_val, y_pred, average="micro", zero_division=0)), 3),
        }
        print(f"threshold {t}   macro-F1 {sweep[t]['macro_f1']}   "
              f"precision {sweep[t]['precision']}   recall {sweep[t]['recall']}")
    threshold = max(sweep, key=lambda t: sweep[t]["macro_f1"])
    y_pred = (proba >= threshold).astype(int)
    per_type = f1_score(y_val, y_pred, average=None, zero_division=0)
    macro = sweep[threshold]["macro_f1"]
    print(f"chosen threshold {threshold}   validation macro-F1 {macro}")
    for name, f in sorted(zip(type_names, per_type), key=lambda x: x[1]):
        print(f"   {f:.2f}  {name}")

    manifest = json.loads(MANIFEST.read_text())
    metadata = {
        "splits_sha256": manifest["splits_sha256"],
        "evaluated_on": "validation segments",
        "n_train_segments": len(train),
        "n_validation_segments": len(val),
        "type_names": type_names,
        "threshold": threshold,
        "threshold_sweep": sweep,
        "macro_f1": macro,
        "per_type_f1": {n: round(float(f), 3) for n, f in zip(type_names, per_type)},
    }
    MODEL_OUT.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, **metadata}, MODEL_OUT)
    RESULTS.write_text(json.dumps(metadata, indent=2))
    print(f"saved -> {MODEL_OUT.relative_to(REPO_ROOT)}, {RESULTS.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
