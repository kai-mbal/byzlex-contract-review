# classifier.py [Python]
# What: Loads the trained clause-type model and labels clauses with CUAD types (step 4).
# Why: Every downstream comparison (market, playbook, risk rules) is per clause type.
#      Each label carries the type's validation F1, so a weak type is shown as weak.
# How it fits: Model trained and saved by backend/scripts/07_train_segment_classifier.py.
#      Called by clause_pipeline.py on segmenter output.

from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np

from . import monitoring

MODEL_PATH = Path(__file__).resolve().parents[3] / "data" / "models" / "clause_classifier_v1.joblib"

# A type whose validation F1 is below this is shown with a "low reliability" marker.
RELIABLE_F1 = 0.5

# Ten equal confidence bands, 0.0 to 1.0. The drift check compares how uploads fall across
# these bands with how CUAD validation clauses fall across them. → D-030
CONFIDENCE_BANDS = np.arange(11) / 10  # exact edges: linspace puts 0.7 at 0.7000000000000001


def band_counts(top_probabilities) -> list[int]:
    """
    Count how many clauses fall in each confidence band.

    Example: band_counts([0.05, 0.93, 0.97]) -> [1, 0, 0, 0, 0, 0, 0, 0, 0, 2]
    """
    counts, _ = np.histogram(np.clip(top_probabilities, 0.0, 1.0), bins=CONFIDENCE_BANDS)
    return [int(c) for c in counts]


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


def classify(texts: list[str], stats: dict | None = None) -> list[list[dict]]:
    """
    Return, for each text, the clause types the model is confident about, best first.

    Example:
        classify(["This Agreement shall be governed by the laws of Delaware."])
        -> [[{"clause_type": "Governing Law", "confidence": 0.98,
              "validation_f1": 0.91, "reliable": True}]]

    If `stats` is given, it receives "confidence_bands": how many texts fell in each band.
    Counts only, never text, so they can go in the audit log.
    """
    bundle = _bundle()
    probabilities = bundle["model"].predict_proba(texts)
    if stats is not None:
        stats["confidence_bands"] = band_counts(probabilities.max(axis=1)) if len(texts) else [0] * 10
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
