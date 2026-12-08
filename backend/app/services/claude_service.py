# claude_service.py [Python]
# What: Makes the three Claude API calls that produce summary, dates, and risks.
# Why: Isolates all LLM logic in one place: prompts, caching, output parsing, verification.
# How it fits: Called by routes/analyze.py with extracted text and returns structured results.

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

from anthropic import Anthropic
from dotenv import load_dotenv

from ..schemas import AnalysisResult, DateExtraction, RiskFlag
from . import monitoring

load_dotenv()

if not os.getenv("ANTHROPIC_API_KEY"):
    raise RuntimeError("ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key.")

_client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5")
# Where Anthropic runs inference. "us" keeps client documents in US processing. → D-022
_INFERENCE_GEO = os.getenv("ANTHROPIC_INFERENCE_GEO", "us")

# Placed in the system prompt so it doesn't re-transmit on every cached call.
_SYSTEM = (
    "You are a careful legal analyst reviewing documents provided by an attorney. "
    "Be precise and conservative. Never infer, assume, or add information not explicitly "
    "present in the document. When uncertain, say so."
)

# ─── one Claude call ──────────────────────────────────────────────────────────
# The document is the first content block, marked cacheable. The three calls run in
# parallel (run_full_analysis), so they rarely share the cache: ~3x input cost in
# exchange for ~3x less waiting. → D-022
#
# SDK 0.42 predates some request fields, so they go through extra_body:
#   fallbacks="default": if a safety classifier declines, the API retries on a fallback model.

def _call_claude(document_text: str, instruction: str, max_tokens: int = 16000) -> str:
    try:
        response = _create(document_text, instruction, max_tokens)
    except Exception:
        monitoring.CLAUDE_CALLS.labels("error").inc()
        raise
    usage = response.usage
    for kind, n in (("input", usage.input_tokens), ("output", usage.output_tokens),
                    ("cache_read", getattr(usage, "cache_read_input_tokens", 0)),
                    ("cache_write", getattr(usage, "cache_creation_input_tokens", 0))):
        monitoring.CLAUDE_TOKENS.labels(kind).inc(n or 0)
    if response.stop_reason == "refusal":
        monitoring.CLAUDE_CALLS.labels("refusal").inc()
        raise RuntimeError("Claude declined to analyze this document.")
    monitoring.CLAUDE_CALLS.labels("ok").inc()
    # The model may return thinking blocks before the answer, so read only the text blocks.
    return "".join(block.text for block in response.content if block.type == "text")


def _create(document_text: str, instruction: str, max_tokens: int):
    return _client.messages.create(
        model=_MODEL,
        max_tokens=max_tokens,  # thinking tokens count toward this, so it is set generously
        system=_SYSTEM,
        extra_headers={"anthropic-beta": "server-side-fallback-2026-07-01"},
        extra_body={"fallbacks": "default", "inference_geo": _INFERENCE_GEO},
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"<document>\n{document_text}\n</document>",
                        "cache_control": {"type": "ephemeral"},
                    },
                    {
                        "type": "text",
                        "text": instruction,
                    },
                ],
            }
        ],
    )


def _parse_json_list(raw: str) -> list:
    """Extract and parse a JSON array from Claude's response.

    Claude sometimes wraps the array in code fences or adds a preamble sentence.
    We try clean parse first, then search for the array anywhere in the response.
    """
    raw = raw.strip()
    # Strip code fences if present
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw.strip())
        raw = raw.strip()
    # If it starts with '[' it's clean, so parse directly
    if raw.startswith("["):
        return json.loads(raw)
    # Claude added preamble text, so find the JSON array anywhere in the response
    match = re.search(r"\[.*\]", raw, re.DOTALL)
    if match:
        return json.loads(match.group())
    raise ValueError(f"No JSON array found in response: {raw[:200]!r}")


# ─── three analysis passes ────────────────────────────────────────────────────

def get_summary(text: str) -> str:
    instruction = (
        "Write a professional summary of this legal document in 3 to 5 sentences. "
        "Cover: the core legal issue or subject matter, the parties involved, "
        "and the current status or key outcome. Use plain language. "
        "Return plain prose only, with no headings, no markdown, no bullet points. "
        "Do not add anything not present in the document."
    )
    return _call_claude(text, instruction)


def extract_dates(text: str) -> list[DateExtraction]:
    instruction = (
        "Extract every significant date from this legal document. "
        "Return ONLY a valid JSON array, with no explanation, no markdown, no prose. "
        "Each object must have exactly these fields:\n"
        '  "label": what this date represents (e.g. "Filing deadline", "Contract execution")\n'
        '  "date": the date as written in the document\n'
        '  "source_snippet": the exact verbatim phrase from the document that contains this date '
        "(max 120 characters)\n"
        '  "confidence": "high", "medium", or "low"\n'
        "If no dates are found, return an empty array []."
    )
    raw = _call_claude(text, instruction)
    try:
        items = _parse_json_list(raw)
    except (json.JSONDecodeError, ValueError) as e:
        # Never log the response itself: it quotes the client's document.
        print(f"[dates] JSON parse failed: {type(e).__name__}")
        return []

    dates = []
    for item in items:
        try:
            dates.append(DateExtraction(**item))
        except Exception:
            print("[dates] Skipping malformed item")
            continue
    return dates


def extract_risks(text: str) -> list[RiskFlag]:
    instruction = (
        "Identify significant risks, concerns, or items requiring attorney attention in this document. "
        "Return ONLY a valid JSON array, with no explanation, no markdown, no prose. "
        "Each object must have exactly these fields:\n"
        '  "description": a clear 1-2 sentence description of the risk\n'
        '  "severity": "high", "medium", or "low"\n'
        '  "category": one of: "deadline", "missing_document", "ambiguous_language", '
        '"compliance", "liability", "other"\n'
        '  "source_snippet": the exact verbatim phrase from the document that most directly '
        "supports this risk (max 150 characters). Copy it character for character. It is "
        "checked against the document and dropped if not found.\n"
        "If the document is a license agreement, assess risk from the licensor's side "
        "(the patent or IP owner), which is the side the reviewing firm represents.\n"
        "If no significant risks are found, return an empty array []."
    )
    raw = _call_claude(text, instruction)
    try:
        items = _parse_json_list(raw)
    except (json.JSONDecodeError, ValueError) as e:
        print(f"[risks] JSON parse failed: {type(e).__name__}")
        return []

    risks = []
    for item in items:
        try:
            risks.append(RiskFlag(**item))
        except Exception:
            print("[risks] Skipping malformed item")
            continue
    return risks


# ─── quote verification ───────────────────────────────────────────────────────
# Legal-grade requirement: a fabricated date or quote in a demo ends the conversation.
# Every source_snippet Claude returns must appear in the extracted text. Items that fail
# are dropped and counted, never shown. → D-008
#
# Matching ignores case and collapses whitespace, because PDF/DOCX extraction turns line
# breaks into spaces or newlines unpredictably (L-02). Nothing else is relaxed.

def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def verify_snippets(items: list, source_text: str) -> tuple[list, int]:
    """
    Returns (items whose source_snippet is in the source, count dropped).

    Example: a RiskFlag quoting "Licensee may assign freely" against a contract that never
    says it -> dropped, count 1.
    """
    source = _normalize(source_text)
    kept = [item for item in items if item.source_snippet.strip() and _normalize(item.source_snippet) in source]
    return kept, len(items) - len(kept)


# ─── orchestrator ─────────────────────────────────────────────────────────────

def run_full_analysis(text: str, document_name: str) -> AnalysisResult:
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=3) as pool:
        summary = pool.submit(get_summary, text)
        raw_dates = pool.submit(extract_dates, text)
        raw_risks = pool.submit(extract_risks, text)
        summary, raw_dates, raw_risks = summary.result(), raw_dates.result(), raw_risks.result()

    dates, dates_dropped = verify_snippets(raw_dates, text)
    for d in dates:
        d.verified = True
    risks, risks_dropped = verify_snippets(raw_risks, text)
    for kind, returned, dropped in (("dates", raw_dates, dates_dropped), ("risks", raw_risks, risks_dropped)):
        monitoring.VERIFY_RETURNED.labels(kind).inc(len(returned))
        monitoring.VERIFY_DROPPED.labels(kind).inc(dropped)
    elapsed = time.perf_counter() - start

    return AnalysisResult(
        document_name=document_name,
        summary=summary,
        dates=dates,
        risks=risks,
        processing_time_seconds=round(elapsed, 2),
        unverified_dates_dropped=dates_dropped,
        unverified_risks_dropped=risks_dropped,
    )
