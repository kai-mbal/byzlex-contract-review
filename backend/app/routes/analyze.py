# routes/analyze.py [Python]
# What: The POST /analyze endpoint, the one the frontend calls with a document.
# Why: Wires upload → extraction → Claude pipeline into a single HTTP call.
# How it fits: Registered in main.py. Calls extractor.py, clause_pipeline.py and claude_service.py.

import hashlib
import uuid
from pathlib import Path

import psycopg

from fastapi import APIRouter, HTTPException, Request, UploadFile

from ..schemas import AnalysisResult
from ..services import audit, claude_service, monitoring
from ..services.clause_pipeline import analyze_clauses, attach_risks
from ..services.playbook import load_playbook
from ..services.extractor import extract_text

router = APIRouter()

UPLOADS_DIR = Path(__file__).resolve().parents[3] / "uploads"
UPLOADS_DIR.mkdir(exist_ok=True)

ALLOWED_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

MAX_BYTES = 20 * 1024 * 1024  # matches the "Max 20 MB" the UI promises (L-06)

# The browser's content_type is a claim, not proof (L-05). A file's first bytes say what it
# really is: every PDF starts with "%PDF-", and a DOCX is a ZIP archive, which starts with "PK\x03\x04".
MAGIC = {
    "application/pdf": b"%PDF-",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": b"PK\x03\x04",
}


# Why an analysis did not complete, as the byzlex_analyses_total{outcome} label. → D-027
_OUTCOME = {413: "rejected_input", 415: "rejected_input", 422: "rejected_input",
            502: "claude_error", 503: "dependency_down"}


@router.post("/analyze", response_model=AnalysisResult)
async def analyze(file: UploadFile, request: Request) -> AnalysisResult:
    """
    Accept a PDF or DOCX file, extract text, run the full Claude pipeline,
    and return summary + verified dates + risks. Counts the outcome for /metrics.
    """
    try:
        result = await _analyze(file, request)
    except HTTPException as exc:
        monitoring.ANALYSES.labels(_OUTCOME.get(exc.status_code, "error")).inc()
        raise
    except Exception:
        monitoring.ANALYSES.labels("error").inc()
        raise
    monitoring.ANALYSES.labels("ok").inc()
    return result


async def _analyze(file: UploadFile, request: Request) -> AnalysisResult:
    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type '{file.content_type}'. Upload a PDF or DOCX.",
        )

    # Save to disk with a unique name so concurrent requests don't collide.
    suffix = ".pdf" if file.content_type == "application/pdf" else ".docx"
    save_path = UPLOADS_DIR / f"{uuid.uuid4()}{suffix}"

    contents = await file.read(MAX_BYTES + 1)  # read at most one byte past the limit
    if len(contents) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="File is larger than 20 MB.")
    if not contents.startswith(MAGIC[file.content_type]):
        raise HTTPException(status_code=415, detail="File contents do not match its type. Upload a real PDF or DOCX.")

    try:
        save_path.write_bytes(contents)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to save upload: {exc}")

    try:
        # ── extract text from the uploaded file ───────────────────────────────
        try:
            with monitoring.STAGE_SECONDS.labels("extract").time():
                text = extract_text(str(save_path), file.content_type)
        except ValueError as exc:
            raise HTTPException(status_code=415, detail=str(exc))

        if not text.strip():
            raise HTTPException(
                status_code=422,
                detail="Could not extract readable text from this file. "
                       "The document may be scanned or image-only.",
            )

        # ── clause pipeline: segment → classify → market comparison ──────────
        try:
            with monitoring.STAGE_SECONDS.labels("clauses").time():
                clause_stats: dict = {}
                clauses, segments_total, missing = analyze_clauses(text, clause_stats)
        except psycopg.OperationalError:
            raise HTTPException(
                status_code=503,
                detail="Market reference database is not running. Start Docker, then `docker compose up -d`.",
            )

        # ── Claude pipeline (timer lives inside run_full_analysis) ────────────
        try:
            with monitoring.STAGE_SECONDS.labels("claude").time():
                result = claude_service.run_full_analysis(
                    text=text,
                    document_name=file.filename or save_path.name,
                )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Analysis failed: {exc}")

        attach_risks(clauses, result.risks, text)  # only verified risks reach here
        result.clauses = clauses
        result.segments_total = segments_total
        result.missing_clauses = missing
        result.playbook_version = load_playbook()["version"]
        result.playbook_status = load_playbook()["status"]
        for c in clauses:
            monitoring.CLAUSE_STATUS.labels(c.status).inc()

        # ── audit: give every finding an id, then log before anything is shown ─
        finding_ids = _assign_finding_ids(result)
        result.analysis_id = str(uuid.uuid4())
        request.state.analysis_id = result.analysis_id  # lets the request log line carry it
        try:
            with monitoring.STAGE_SECONDS.labels("audit").time():
                audit.append("analysis.created", result.analysis_id, {
                    # The document is identified by fingerprint, never by name or text: a filename
                    # alone can reveal a privileged matter. → D-026
                    "document_sha256": hashlib.sha256(contents).hexdigest(),
                    "bytes": len(contents),
                    "content_type": file.content_type,
                    "model": claude_service._MODEL,
                    "playbook_version": result.playbook_version,
                    "segments_total": segments_total,
                    # Drift signal: how confident the clause model was, in ten bands. Counts only. → D-030
                    "confidence_bands": clause_stats.get("confidence_bands", [0] * 10),
                    "finding_ids": finding_ids,
                    "unverified_dropped": {"dates": result.unverified_dates_dropped,
                                           "risks": result.unverified_risks_dropped},
                })
        except psycopg.OperationalError:
            monitoring.AUDIT_WRITE_FAILURES.labels("analysis.created").inc()
            # Fail closed: an analysis nobody can account for is not shown. → D-026
            raise HTTPException(status_code=503, detail="Audit log is unavailable, so the result was withheld. "
                                                        "Start Docker, then `docker compose up -d`.")
        return result

    finally:
        # Always clean up the temp file. Don't leave client documents on disk.
        if save_path.exists():
            save_path.unlink()


def _assign_finding_ids(result: AnalysisResult) -> list[str]:
    """
    Give every finding a stable id an attorney's decision can point at, and return them all.

    Example: AI risk #0 -> "ai-0", rule R05 on clause 7 -> "rule-c7-R05-0",
             first missing check, Audit Rights -> "missing-M-AR-0"
    """
    ids = []
    for i, risk in enumerate(result.risks):
        risk.finding_id = f"ai-{i}"
        ids.append(risk.finding_id)
    for clause in result.clauses:
        for j, f in enumerate(clause.findings):
            f.finding_id = f"rule-c{clause.index}-{f.rule_id}-{j}"
            ids.append(f.finding_id)
    for j, f in enumerate(result.missing_clauses):
        f.finding_id = f"missing-{f.rule_id}-{j}"
        ids.append(f.finding_id)
    return ids
