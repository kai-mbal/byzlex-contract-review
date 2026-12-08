# drift.py [Python]
# What: The drift check. Compares how confident the clause model has been on recent uploads with
#       how confident it was on CUAD validation clauses, and says whether uploads still look like
#       the contracts the model was trained and measured on.
# Why: The published precision and recall hold only for contracts like CUAD's. If uploads drift
#      away (a new contract type, scanned text, another jurisdiction's drafting), the clause types
#      become less trustworthy long before anyone notices a wrong label. → D-030
# How it fits: The baseline is written by backend/scripts/08_quality_check.py. Live counts come
#      from the `confidence_bands` each analysis records in the audit log (routes/analyze.py),
#      so they survive restarts. Served at GET /drift (main.py).

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import audit

BASELINE_PATH = Path(__file__).resolve().parents[3] / "data" / "results" / "drift_baseline_v1.json"

MIN_CLAUSES = 300      # below this, the comparison is mostly noise
PSI_WATCH = 0.10       # conventional PSI cut-offs: under 0.10 stable, 0.10 to 0.25 watch, above drift
PSI_DRIFT = 0.25
SMOOTHING = 1e-4       # stands in for an empty band, so the log never sees zero


def psi(expected: list[float], actual: list[float]) -> float:
    """
    Population stability index between two distributions over the same bands (shares, not counts).
    0 means identical. It grows as clauses move between bands.

    Example: psi([0.5, 0.5], [0.5, 0.5]) -> 0.0
             psi([0.5, 0.5], [0.9, 0.1]) -> 0.879
    """
    total = 0.0
    for e, a in zip(expected, actual):
        e, a = max(e, SMOOTHING), max(a, SMOOTHING)
        total += (a - e) * math.log(a / e)
    return round(total, 3)


def shares(counts: list[int]) -> list[float]:
    n = sum(counts)
    return [c / n for c in counts] if n else [0.0] * len(counts)


def assess(baseline: dict, live_counts: list[int], n_analyses: int) -> dict:
    """
    The verdict for one window, from the baseline and the summed live band counts.

    Example: 12 analyses, 900 clauses, PSI 0.04 ->
        {"status": "stable", "psi": 0.04, "clauses": 900, "analyses": 12, ...}
    """
    n = sum(live_counts)
    live = shares(live_counts)
    threshold_band = int(round(baseline["threshold"] * 10))  # bands below the label threshold
    result = {
        "analyses": n_analyses,
        "clauses": n,
        "min_clauses": MIN_CLAUSES,
        "baseline": {"source": baseline["source"], "clauses": baseline["n_segments"],
                     "unrecognized_share": baseline["unrecognized_share"]},
        "unrecognized_share": round(sum(live[:threshold_band]), 3) if n else None,
        "band_shares": [round(x, 3) for x in live],
        "baseline_band_shares": baseline["band_shares"],
    }
    if n < MIN_CLAUSES:
        return {"status": "insufficient_data", "psi": None, **result}
    value = psi(baseline["band_shares"], live)
    status = "stable" if value < PSI_WATCH else "watch" if value < PSI_DRIFT else "drift"
    return {"status": status, "psi": value, **result}


def check(days: int = 30) -> dict:
    """Assess the last `days` days of analyses. Raises FileNotFoundError if no baseline exists."""
    baseline = json.loads(BASELINE_PATH.read_text())
    since = datetime.now(timezone.utc) - timedelta(days=days)
    details = [d for d in audit.created_since(since) if "confidence_bands" in d]
    live = [sum(d["confidence_bands"][i] for d in details) for i in range(len(baseline["band_shares"]))]
    return {"window_days": days, **assess(baseline, live, len(details))}
