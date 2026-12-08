"""
Scores the clause segmenter (pipeline step 2) against attorney-marked CUAD spans.

THE QUESTION
    When the segmenter cuts a contract into clauses, does each clause an attorney marked
    land inside one segment, or get cut in half? A cut clause is classified on half its
    words and compared to the market on half its meaning.

TWO NUMBERS
    contained -- the attorney span sits entirely inside a single segment.
    mostly    -- one segment covers at least 80% of the span (a boundary nicked an edge).

THE BASELINE
    One giant segment would score 100% contained and be useless, so the score only means
    something next to segment size. The baseline cuts every 80 words (the segmenter's own
    median) with no regard for structure. The segmenter must beat it by a wide margin.

SPLITS
    The segmenter has no training, but its rules were tuned by looking at training
    contracts. So training is "tuned on", validation is the honest number. Test stays sealed
    (D-006).

Run:  python3 backend/scripts/06_eval_segmenter.py
"""

import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from backend.app.services.segmenter import Clause, segment  # noqa: E402

CUAD = REPO_ROOT / "data" / "CUADv1.json"
CLAUSES_DIR = REPO_ROOT / "data" / "clauses"
MANIFEST = REPO_ROOT / "data" / "splits" / "manifest_v1.json"
RESULTS = REPO_ROOT / "data" / "results" / "segmenter_v1.json"


def fixed_windows(text: str, size: int = 80) -> list[Clause]:
    """The baseline: a new segment every `size` words, ignoring the contract's structure."""
    word_starts = [m.start() for m in re.finditer(r"\S+", text)][::size]
    ends = word_starts[1:] + [len(text)]
    return [Clause(i, text[s:e], s, e) for i, (s, e) in enumerate(zip(word_starts, ends))]


def evaluate(split: str, contracts: dict[str, str], segmenter=segment) -> dict:
    spans = defaultdict(list)
    for line in (CLAUSES_DIR / f"{split}_clauses.jsonl").read_text().splitlines():
        row = json.loads(line)
        spans[row["contract_id"]].append((row["char_start"], row["char_end"]))

    contained = mostly = total = 0
    lengths = []
    for contract_id, marked in spans.items():
        segments = segmenter(contracts[contract_id])
        lengths += [s.word_count for s in segments]
        for start, end in marked:
            total += 1
            best = max(min(end, s.char_end) - max(start, s.char_start) for s in segments)
            contained += best == end - start
            mostly += best >= 0.8 * (end - start)

    return {
        "contracts": len(spans),
        "attorney_spans": total,
        "contained": round(contained / total, 3),
        "mostly_contained": round(mostly / total, 3),
        "segment_words_median": statistics.median(lengths),
        "segments_per_contract": round(len(lengths) / len(spans), 1),
    }


def main() -> None:
    contracts = {c["title"]: c["paragraphs"][0]["context"] for c in json.loads(CUAD.read_text())["data"]}
    results = {split: evaluate(split, contracts) for split in ("train", "validation")}
    results["baseline_validation"] = evaluate("validation", contracts, fixed_windows)
    for split, r in results.items():
        print(f"{split:<19} contained {r['contained']:.1%}   mostly {r['mostly_contained']:.1%}   "
              f"median {r['segment_words_median']} words   {r['segments_per_contract']} segments/contract")

    manifest = json.loads(MANIFEST.read_text())
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps({"splits_sha256": manifest["splits_sha256"], **results}, indent=2))
    print(f"saved -> {RESULTS.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
