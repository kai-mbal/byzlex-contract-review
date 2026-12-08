# clause_pipeline.py [Python]
# What: Runs the clause-level pipeline on one contract: segment (step 2), classify (step 4),
#       compare to market and to the firm playbook (step 7), and run the rule-based risk
#       baseline. It returns one ClauseResult per clause, each with a review status, plus missing-clause
#       findings. attach_risks() then pins each verified AI risk to the clause it quotes.
# Why: Keeps the route thin and gives the clause steps one place to be tested end to end.
# How it fits: Called by routes/analyze.py alongside claude_service.run_full_analysis().

from ..schemas import (ClauseResult, ClauseTypeLabel, MarketComparison, MarketNeighbour,
                       PlaybookEntry, RiskFlag, RuleFinding)
from .classifier import classify
from .playbook import playbook_for
from .risk_rules import TYPES_WITH_RULES, check_clause, check_missing, collapse_whitespace
from .retrieval import retrieve_comparables
from .segmenter import segment

NEIGHBOURS_SHOWN = 3


def analyze_clauses(text: str, stats: dict | None = None) -> tuple[list[ClauseResult], int, list[RuleFinding]]:
    """
    Return (every clause, total segments found, missing clauses).

    Every clause is returned, so the attorney can see what was and was not checked (D-023).
    Clauses with no confident type (definitions, recitals, boilerplate) come back with
    status "not_recognized" and nothing else. Market comparison uses the clause's most confident
    *reliable* type only. A comparison built on a type the model often gets wrong would compare
    against the wrong set.

    `stats`, if given, is filled by the classifier with per-band confidence counts (D-030).
    """
    segments = segment(text)
    labels_per_segment = classify([s.text for s in segments], stats) if segments else []

    results = []
    for clause, labels in zip(segments, labels_per_segment):
        if not labels:
            results.append(ClauseResult(index=clause.index, text=clause.text, char_start=clause.char_start,
                                        char_end=clause.char_end, types=[], market=None))
            continue
        market = None
        reliable = [label for label in labels if label["reliable"]]
        if reliable:
            comparables = retrieve_comparables(clause.text, reliable[0]["clause_type"], k=NEIGHBOURS_SHOWN)
            market = MarketComparison(
                clause_type=comparables.clause_type,
                n_contracts=comparables.n_contracts,
                tier=comparables.tier,
                framing=comparables.framing,
                neighbours=[MarketNeighbour(**{k: n[k] for k in ("contract_id", "text", "similarity")})
                            for n in comparables.neighbours],
            )
        # Playbook: first predicted type the playbook covers. Shown for low-reliability types
        # too. The UI already marks the type as uncertain, and the attorney reads both.
        playbook_type, entries = None, []
        for label in labels:
            entries = playbook_for(label["clause_type"])
            if entries:
                playbook_type = label["clause_type"]
                break

        types = [label["clause_type"] for label in labels]
        findings = [RuleFinding(**f) for f in check_clause(clause.text, clause.char_start, types, text)]
        if findings:
            status = "flagged"
        elif TYPES_WITH_RULES & set(types):
            status = "checked"
        else:
            status = "no_checks"

        results.append(ClauseResult(
            index=clause.index,
            text=clause.text,
            char_start=clause.char_start,
            char_end=clause.char_end,
            types=[ClauseTypeLabel(**label) for label in labels],
            market=market,
            playbook_type=playbook_type,
            playbook=[PlaybookEntry(**e) for e in entries],
            findings=findings,
            status=status,
        ))

    found_types = {t.clause_type for c in results for t in c.types}
    missing = [RuleFinding(**f) for f in check_missing(found_types)]
    return results, len(segments), missing


def attach_risks(clauses: list[ClauseResult], risks: list[RiskFlag], text: str) -> None:
    """
    Pin each verified AI risk to the one clause whose text contains its quote, in place.

    Matching mirrors verify_snippets() (case and whitespace ignored), so every risk that passed
    verification can be located. A quote found twice, or one that crosses a clause boundary,
    stays unpinned (clause_index None) rather than guess. A pinned risk marks its clause flagged.

    Example: a risk quoting "royalty of one percent (1%)", which appears once, inside clause 7
        -> risk.clause_index = 7, clauses[7].status = "flagged"
    """
    collapsed, positions = collapse_whitespace(text)
    # Lower-case character by character so positions[] still lines up (a few Unicode letters
    # lower-case to two characters, and those stay as-is and simply fail to match).
    haystack = "".join(ch.lower() if len(ch.lower()) == 1 else ch for ch in collapsed)

    for risk in risks:
        risk.clause_index = None  # whatever Claude put here is discarded
        needle = collapse_whitespace(risk.source_snippet.strip())[0].lower()
        first = haystack.find(needle) if needle else -1
        if first == -1 or haystack.find(needle, first + 1) != -1:
            continue
        start, end = positions[first], positions[first + len(needle) - 1] + 1
        for c in clauses:
            if c.char_start <= start and end <= c.char_end:
                risk.clause_index = c.index
                c.status = "flagged"
                break
