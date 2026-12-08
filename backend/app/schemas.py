# schemas.py [Python]
# What: Pydantic data models: the "shapes" of data flowing through the API.
# Why: FastAPI uses these to validate output and generate API docs automatically.
# How it fits: Imported by claude_service.py (builds these objects) and routes/analyze.py (returns them).

from pydantic import BaseModel
from typing import Literal


class DateExtraction(BaseModel):
    label: str           # human-readable name, e.g. "Filing deadline"
    date: str            # string not datetime: legal dates can be partial ("Q4 2024")
    source_snippet: str  # verbatim phrase from the doc that contains this date
    confidence: Literal["high", "medium", "low"]
    verified: bool = False  # True only if source_snippet found verbatim in source text


class RiskFlag(BaseModel):
    description: str
    severity: Literal["high", "medium", "low"]
    category: Literal[
        "deadline",
        "missing_document",
        "ambiguous_language",
        "compliance",
        "liability",
        "other",
    ]
    source_snippet: str
    # Set by clause_pipeline.attach_risks(), never by Claude: the clause whose text contains the
    # quote, or None when the quote spans clauses or appears more than once. → D-023
    clause_index: int | None = None
    finding_id: str = ""  # set by routes/analyze.py. What an attorney's review decision points at → D-026

class ClauseTypeLabel(BaseModel):
    clause_type: str      # one of the 37 CUAD types
    confidence: float     # model probability, 0 to 1. Only labels above the saved threshold appear
    validation_f1: float  # how often this type is right on held-out contracts
    reliable: bool        # validation_f1 >= classifier.RELIABLE_F1


class MarketNeighbour(BaseModel):
    contract_id: str      # public SEC filing in the CUAD training split
    text: str
    similarity: float


class MarketComparison(BaseModel):
    clause_type: str
    n_contracts: int      # distinct contracts behind this comparison → D-015
    tier: Literal["market", "limited", "insufficient"]
    framing: str          # the only sentence this tier may use
    neighbours: list[MarketNeighbour]


class PlaybookEntry(BaseModel):
    id: str               # e.g. "AA-P", a stable reference into data/playbook/*.json
    position: Literal["preferred", "fallback", "unacceptable"]
    text: str
    note: str             # why the firm holds this position, from its client's side


class RuleFinding(BaseModel):
    rule_id: str          # "R05" per-clause rule, "M-AR" missing-clause check (risk_rules.py)
    clause_type: str
    severity: Literal["high", "medium", "low"]
    finding: str
    playbook_ref: str     # playbook entry id this deviates toward or is missing
    evidence: str | None  # exact contract text that triggered the rule, or None for a missing clause
    evidence_start: int | None
    evidence_end: int | None
    finding_id: str = ""  # set by routes/analyze.py → D-026


class ClauseResult(BaseModel):
    index: int
    text: str
    char_start: int       # source_text[char_start:char_end] == text
    char_end: int
    types: list[ClauseTypeLabel]
    market: MarketComparison | None  # None when no label is reliable enough to compare on
    playbook_type: str | None = None  # the clause type the playbook entries below belong to
    playbook: list[PlaybookEntry] = []
    findings: list[RuleFinding] = []
    # flagged: a rule or AI finding · checked: rules ran, none fired · no_checks: typed, but no
    # rule covers its type · not_recognized: no confident type, nothing ran. Never "safe". → D-023
    status: Literal["flagged", "checked", "no_checks", "not_recognized"] = "not_recognized"


class AnalysisResult(BaseModel):
    analysis_id: str = ""          # key into the audit log. Review decisions are posted against it
    document_name: str
    summary: str
    dates: list[DateExtraction]
    risks: list[RiskFlag]
    processing_time_seconds: float
    unverified_dates_dropped: int  # count of dates Claude returned that failed verification
    unverified_risks_dropped: int = 0  # same check for risk quotes (closes L-01)
    clauses: list[ClauseResult] = []
    segments_total: int = 0        # all segments found. Every one is in clauses[] → D-023
    missing_clauses: list[RuleFinding] = []  # expected clause types not detected
    playbook_version: str = ""
    playbook_status: str = ""      # shown in the UI verbatim. Says whether an attorney reviewed it
