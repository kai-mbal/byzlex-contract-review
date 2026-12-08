# classifier.py [Python]
# What: Loads the trained clause-type model and labels clauses with CUAD types (step 4).
# Why: Every downstream comparison (market, playbook, risk rules) is per clause type.
#      Each label carries the type's validation F1, so a weak type is shown as weak.
# How it fits: Model trained and saved by backend/scripts/07_train_segment_classifier.py.
#      Called by clause_pipeline.py on segmenter output.

from functools import lru_cache
from pathlib import Path

import joblib

from . import monitoring

MODEL_PATH = Path(__file__).resolve().parents[3] / "data" / "models" / "clause_classifier_v1.joblib"

# A type whose validation F1 is below this is shown with a "low reliability" marker.
RELIABLE_F1 = 0.5


@lru_cache(maxsize=1)
def _bundle() -> dict:
    # joblib files can execute code when loaded. Only ever load the file our own training
    # script wrote, never a model file that arrived from outside.
    if not MODEL_PATH.exists():
        raise RuntimeError(
            f"Clause model missing at {MODEL_PATH}. "
            "Run: python3 backend/scripts/07_train_segment_classifier.py"
        )
    return joblib.load(MODEL_PATH)


def classify(texts: list[str]) -> list[list[dict]]:
    """
    Return, for each text, the clause types the model is confident about, best first.

    Example:
        classify(["This Agreement shall be governed by the laws of Delaware."])
        -> [[{"clause_type": "Governing Law", "confidence": 0.98,
              "validation_f1": 0.91, "reliable": True}]]
    """
    bundle = _bundle()
    probabilities = bundle["model"].predict_proba(texts)
    results = []
    for row in probabilities:
        monitoring.CLASSIFIER_TOP_PROB.observe(float(row.max()))  # drift signal → D-027
        labels = [
            {
                "clause_type": name,
                "confidence": round(float(p), 3),
                "validation_f1": bundle["per_type_f1"][name],
                "reliable": bundle["per_type_f1"][name] >= RELIABLE_F1,
            }
            for name, p in zip(bundle["type_names"], row)
            if p >= bundle["threshold"]
        ]
        results.append(sorted(labels, key=lambda label: -label["confidence"]))
    return results
