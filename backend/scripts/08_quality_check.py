"""
Quality check for the deployed clause model, and the baseline the drift check compares against.

WHAT IT CHECKS
    1. The model was trained on the recorded split (its splits_sha256 matches the manifest).
    2. Re-scored on the validation segments, its macro F1, precision and recall at the deployed
       threshold are no more than TOLERANCE below the published baseline in
       data/results/segment_classifier_v1.json.
    3. No clause type that the published results call reliable (F1 0.5 or above) has fallen
       below 0.5. Reliability decides whether the app shows a market comparison for that type.
    Exit code 0 means pass, 1 means fail. Run it after retraining and before using a new model.

WHAT IT WRITES
    data/results/quality_check.json      this run's numbers and verdict
    data/results/drift_baseline_v1.json  how confident the model is across CUAD validation
                                          segments, in ten bands. GET /drift compares uploads
                                          against it (D-030). Rewritten each run.

The test split is not touched (D-006).

Run:  python backend/scripts/08_quality_check.py      (about 1 minute, needs data/CUADv1.json)
"""

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import f1_score, precision_score, recall_score

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from backend.app.services.classifier import MODEL_PATH, RELIABLE_F1, band_counts  # noqa: E402

RESULTS = REPO_ROOT / "data" / "results"
BASELINE = RESULTS / "segment_classifier_v1.json"
MANIFEST = REPO_ROOT / "data" / "splits" / "manifest_v1.json"
TOLERANCE = 0.02

# Reuse the training script's segment labelling, so the check scores exactly what training did.
_spec = importlib.util.spec_from_file_location("train07", Path(__file__).parent / "07_train_segment_classifier.py")
train07 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(train07)


def main() -> int:
    published = json.loads(BASELINE.read_text())
    bundle = joblib.load(MODEL_PATH)  # our own training output only (see classifier.py)
    manifest = json.loads(MANIFEST.read_text())
    problems = []

    if bundle["splits_sha256"] != manifest["splits_sha256"]:
        problems.append("model was trained on a different split than data/splits/manifest_v1.json")

    contracts = {c["title"]: c["paragraphs"][0]["context"] for c in json.loads(train07.CUAD.read_text())["data"]}
    val = train07.labeled_segments("validation", contracts)
    names = bundle["type_names"]
    y_true = np.array([[t in e["types"] for t in names] for e in val], dtype=int)
    proba = bundle["model"].predict_proba([e["text"] for e in val])
    y_pred = (proba >= bundle["threshold"]).astype(int)

    now = {
        "macro_f1": round(float(f1_score(y_true, y_pred, average="macro", zero_division=0)), 3),
        "precision": round(float(precision_score(y_true, y_pred, average="micro", zero_division=0)), 3),
        "recall": round(float(recall_score(y_true, y_pred, average="micro", zero_division=0)), 3),
    }
    then = {"macro_f1": published["macro_f1"], **{k: published["threshold_sweep"][str(published["threshold"])][k]
                                                 for k in ("precision", "recall")}}
    print(f"validation segments: {len(val):,}   threshold {bundle['threshold']}")
    for k in now:
        flag = "FAIL" if now[k] < then[k] - TOLERANCE else "ok"
        print(f"   {k:<10} published {then[k]:.3f}   now {now[k]:.3f}   {flag}")
        if flag == "FAIL":
            problems.append(f"{k} fell from {then[k]} to {now[k]}")

    per_type = dict(zip(names, (round(float(f), 3) for f in f1_score(y_true, y_pred, average=None, zero_division=0))))
    for name, f in published["per_type_f1"].items():
        if f >= RELIABLE_F1 and per_type.get(name, 0.0) < RELIABLE_F1:
            problems.append(f"{name} was reliable (F1 {f}) and is now {per_type.get(name, 0.0)}")

    top = proba.max(axis=1)
    counts = band_counts(top)
    baseline = {
        "source": "CUAD v1 validation segments",
        "created": date.today().isoformat(),
        "splits_sha256": manifest["splits_sha256"],
        "threshold": bundle["threshold"],
        "n_segments": len(val),
        "band_edges": [round(x / 10, 1) for x in range(11)],
        "band_counts": counts,
        "band_shares": [round(c / len(val), 4) for c in counts],
        "unrecognized_share": round(float((top < bundle["threshold"]).mean()), 3),
    }
    (RESULTS / "drift_baseline_v1.json").write_text(json.dumps(baseline, indent=2))
    print(f"drift baseline: {baseline['unrecognized_share']:.1%} of validation segments below the label threshold")

    report = {"date": date.today().isoformat(), "passed": not problems, "problems": problems,
              "tolerance": TOLERANCE, "published": then, "now": now, "per_type_f1": per_type}
    (RESULTS / "quality_check.json").write_text(json.dumps(report, indent=2))
    print("PASS" if not problems else "FAIL\n   " + "\n   ".join(problems))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
