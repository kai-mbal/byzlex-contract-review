"""
Turns CUAD's question-answering annotations into flat clause records, one per line,
ready to embed into Index A.

Why this exists: CUAD stores clauses as character offsets into a whole contract, nested
three levels deep. Index A needs the opposite shape -- one row per clause, with its type
attached. This script is that transformation, and nothing else.

No chunking happens here. CUAD spans are attorney-drawn clause boundaries, and slicing them
into fixed windows would destroy the one thing that makes this corpus valuable. See the
span-length measurements in docs/DATA.md.

Run:  python3 backend/scripts/03_extract_clauses.py
Out:  data/clauses/train_clauses.jsonl  (and one file per split)
"""

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = REPO_ROOT / "data" / "CUADv1.json"
MANIFEST = REPO_ROOT / "data" / "splits" / "manifest_v1.json"
OUT_DIR = REPO_ROOT / "data" / "clauses"

# Metadata answers, not clause language. "How does the market write this clause?" is not
# a meaningful question about a date or a party name, and embedding them puts noise into
# Index A that competes with real clauses at retrieval time.
EXCLUDED_TYPES = {"Document Name", "Parties", "Agreement Date", "Effective Date"}

MIN_WORDS = 5


def load_manifest(path: Path = MANIFEST) -> dict[str, str]:
    """Return {contract_id: split_name} so every clause can be tagged with its split."""
    manifest = json.loads(path.read_text())
    return {
        contract_id: split_name
        for split_name, contract_ids in manifest["splits"].items()
        for contract_id in contract_ids
    }


def extract_clauses(source: Path = SOURCE, manifest: dict[str, str] | None = None) -> list[dict]:
    """Flatten CUAD into one record per clause span.

    Each record keeps `char_start` and `char_end` so any quote shown to a user can later
    be proved against the source contract rather than trusted. → D-005
    """
    manifest = manifest or load_manifest()
    corpus = json.loads(source.read_text())

    clauses = []
    for contract in corpus["data"]:
        contract_id = contract["title"]
        context = contract["paragraphs"][0]["context"]

        for qa in contract["paragraphs"][0]["qas"]:
            clause_type = qa["id"].split("__")[-1]
            if clause_type in EXCLUDED_TYPES:
                continue

            for position, answer in enumerate(qa["answers"]):
                text = answer["text"]
                if len(text.split()) < MIN_WORDS:
                    continue

                start = answer["answer_start"]
                end = start + len(text)
                if context[start:end] != text:
                    raise ValueError(f"offset mismatch in {contract_id} / {clause_type}")

                clauses.append(
                    {
                        "clause_id": f"{contract_id}__{clause_type}__{position}",
                        "contract_id": contract_id,
                        "split": manifest[contract_id],
                        "clause_type": clause_type,
                        "text": text,
                        "char_start": start,
                        "char_end": end,
                        "word_count": len(text.split()),
                    }
                )

    return clauses


def main() -> None:
    clauses = extract_clauses()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for split_name in ("train", "validation", "test"):
        rows = [c for c in clauses if c["split"] == split_name]
        out = OUT_DIR / f"{split_name}_clauses.jsonl"
        out.write_text("".join(json.dumps(row) + "\n" for row in rows))
        types = len({r["clause_type"] for r in rows})
        print(f"{split_name:11s} {len(rows):6,} clauses  {types:2d} types  -> {out.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
