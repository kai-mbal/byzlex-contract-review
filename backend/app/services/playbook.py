# playbook.py [Python]
# What: Looks up the firm's playbook (Index B) for a clause type: the preferred, fallback and
#       unacceptable language the firm has written for it.
# Why: "How does this compare to what *your firm* requires?" is the question attorneys ask
#      (D-013). The playbook is shown beside the clause. It does not judge the clause.
#      Embedding similarity was tested for that and cannot tell the positions apart. → D-020
# How it fits: Called by clause_pipeline.py for every typed clause. Judging the clause's
#      position is the job of risk_rules.py.

import json
from functools import lru_cache
from pathlib import Path

PLAYBOOK_PATH = Path(__file__).resolve().parents[3] / "data" / "playbook" / "ip_license_licensor_v1.json"


@lru_cache(maxsize=1)
def load_playbook() -> dict:
    return json.loads(PLAYBOOK_PATH.read_text())


def playbook_for(clause_type: str) -> list[dict]:
    """
    Return the playbook entries for one clause type, in preferred → fallback → unacceptable order.

    Example:
        playbook_for("Audit Rights")
        -> [{"id": "AR-P", "position": "preferred", "text": "Licensee shall keep...", "note": "..."},
            {"id": "AR-F", "position": "fallback", ...}, {"id": "AR-U", "position": "unacceptable", ...}]
        playbook_for("Source Code Escrow") -> []   (the playbook does not cover it)
    """
    return [
        {k: e[k] for k in ("id", "position", "text", "note")}
        for e in load_playbook()["entries"]
        if e["clause_type"] == clause_type
    ]
