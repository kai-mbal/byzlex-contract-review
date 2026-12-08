# routes/review.py [Python]
# What: The human-review endpoints. An attorney accepts, rejects or edits each finding, then
#       signs off. Also the audit trail for one analysis and a whole-chain integrity check.
# Why: Byzlex's output is a draft for an attorney, never a conclusion. These endpoints make the
#      attorney's judgment the recorded last step. → D-026
# How it fits: Registered in main.py. Every write goes through services/audit.py.

import uuid
from typing import Literal

import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator

from ..services import audit, monitoring

router = APIRouter()

# No login exists yet (L-13), so the reviewer's name is typed, not proven. The actor string
# says so, so nobody reading the log later mistakes it for an authenticated identity.
UNAUTHENTICATED = " (unauthenticated)"


class Decision(BaseModel):
    finding_id: str = Field(min_length=1, max_length=100)
    decision: Literal["accept", "reject", "edit"]
    reviewer: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=2000)
    edited_text: str | None = Field(default=None, max_length=5000)  # the attorney's wording

    @model_validator(mode="after")
    def edit_needs_text(self):
        if self.decision == "edit" and not (self.edited_text or "").strip():
            raise ValueError("an 'edit' decision needs edited_text")
        if self.decision != "edit":
            self.edited_text = None
        return self


class SignOff(BaseModel):
    reviewer: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=2000)


def _analysis_id(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        raise HTTPException(status_code=404, detail="Unknown analysis.")


def _created(rows: list[dict]) -> dict:
    for r in rows:
        if r["action"] == "analysis.created":
            return r
    raise HTTPException(status_code=404, detail="Unknown analysis.")


def _signed_off(rows: list[dict]) -> bool:
    return any(r["action"] == "review.signed_off" for r in rows)


def _latest_decisions(rows: list[dict]) -> dict[str, str]:
    """finding_id -> most recent decision. Earlier decisions stay in the log as history."""
    return {r["detail"]["finding_id"]: r["detail"]["decision"] for r in rows if r["action"] == "review.decided"}


def _db_down():
    return HTTPException(status_code=503, detail="Audit log is unavailable. Start Docker, then `docker compose up -d`.")


@router.post("/analyses/{analysis_id}/decisions")
def decide(analysis_id: str, body: Decision):
    aid = _analysis_id(analysis_id)

    def check(rows: list[dict]) -> None:
        created = _created(rows)
        if body.finding_id not in created["detail"]["finding_ids"]:
            raise HTTPException(status_code=422, detail=f"Finding '{body.finding_id}' is not part of this analysis.")
        if _signed_off(rows):
            raise HTTPException(status_code=409, detail="This analysis is signed off, so decisions are closed.")

    try:
        entry = audit.append(
            "review.decided", aid,
            {"finding_id": body.finding_id, "decision": body.decision,
             "note": body.note, "edited_text": body.edited_text},
            actor=f"reviewer:{body.reviewer.strip()}{UNAUTHENTICATED}",
            precondition=check,
        )
    except psycopg.OperationalError:
        monitoring.AUDIT_WRITE_FAILURES.labels("review.decided").inc()
        raise _db_down()
    return {"recorded": True, "audit_id": entry["id"], "hash": entry["hash"]}


@router.post("/analyses/{analysis_id}/signoff")
def sign_off(analysis_id: str, body: SignOff):
    aid = _analysis_id(analysis_id)
    summary: dict[str, int] = {}

    def check(rows: list[dict]) -> None:
        created = _created(rows)
        if _signed_off(rows):
            raise HTTPException(status_code=409, detail="Already signed off.")
        decided = _latest_decisions(rows)
        outstanding = [f for f in created["detail"]["finding_ids"] if f not in decided]
        if outstanding:
            raise HTTPException(
                status_code=409,
                detail=f"{len(outstanding)} finding(s) have no decision yet. Every finding needs one before sign-off.",
            )
        for d in decided.values():
            summary[d] = summary.get(d, 0) + 1

    try:
        entry = audit.append(
            "review.signed_off", aid, {"note": body.note, "decisions": summary},
            actor=f"reviewer:{body.reviewer.strip()}{UNAUTHENTICATED}",
            precondition=check,
        )
    except psycopg.OperationalError:
        monitoring.AUDIT_WRITE_FAILURES.labels("review.signed_off").inc()
        raise _db_down()
    return {"signed_off": True, "audit_id": entry["id"], "hash": entry["hash"], "decisions": summary}


@router.get("/analyses/{analysis_id}/audit")
def trail(analysis_id: str):
    try:
        rows = audit.entries_for(_analysis_id(analysis_id))
    except psycopg.OperationalError:
        raise _db_down()
    _created(rows)  # 404 if this analysis was never logged
    return {"analysis_id": analysis_id, "signed_off": _signed_off(rows), "entries": rows}


@router.get("/audit/verify")
def verify():
    try:
        return audit.verify_chain()
    except psycopg.OperationalError:
        raise _db_down()
