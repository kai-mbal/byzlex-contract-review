# audit.py [Python]
# What: The append-only, hash-chained audit log: every analysis and every attorney decision.
# Why: A legal tool must show who decided what, when, on which document, and prove the record
#      was not edited afterwards. → D-026
# How it fits: routes/analyze.py writes `analysis.created`, and routes/review.py writes review
#      decisions and sign-off. Lives in the same Postgres as Index A (docker-compose.yml).
#
# Two layers, because each catches what the other cannot:
#   1. A trigger refuses UPDATE / DELETE / TRUNCATE. Stops app bugs and casual edits.
#   2. Each row stores the SHA-256 of the previous row. Catches anyone who disables the
#      trigger (the table owner can), because one changed row breaks every hash after it.
# Neither catches deleting the newest rows. That needs the head hash recorded elsewhere
# (RUNBOOK.md). Target: S3 Object Lock in the customer's account (SECURITY.md).

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone
from typing import Callable

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from .retrieval import _dsn

TABLE = os.environ.get("AUDIT_TABLE", "audit_log")  # tests point this at a throwaway table
GENESIS = "0" * 64  # the "previous hash" of the very first row
_ready: set[str] = set()  # tables whose schema this process has already ensured


def _canonical(ts: datetime, actor: str, action: str, analysis_id: str, detail: dict, prev_hash: str) -> bytes:
    """One fixed byte form per row, so the hash recomputed from Postgres matches the one written."""
    return json.dumps(
        {
            "ts": ts.astimezone(timezone.utc).isoformat(),
            "actor": actor,
            "action": action,
            "analysis_id": str(analysis_id),
            "detail": detail,
            "prev_hash": prev_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _row_hash(*fields) -> str:
    return hashlib.sha256(_canonical(*fields)).hexdigest()


def _ensure_schema(conn: psycopg.Connection) -> None:
    if TABLE in _ready:
        return
    t = sql.Identifier(TABLE)
    conn.execute(sql.SQL("""
        CREATE TABLE IF NOT EXISTS {t} (
            id          BIGSERIAL PRIMARY KEY,
            ts          TIMESTAMPTZ NOT NULL,
            actor       TEXT NOT NULL,
            action      TEXT NOT NULL,
            analysis_id UUID NOT NULL,
            detail      JSONB NOT NULL,
            prev_hash   TEXT NOT NULL,
            hash        TEXT NOT NULL UNIQUE
        )""").format(t=t))
    conn.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {i} ON {t} (analysis_id)").format(
        i=sql.Identifier(f"{TABLE}_analysis_idx"), t=t))
    conn.execute("""
        CREATE OR REPLACE FUNCTION audit_refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit log is append-only: % refused', TG_OP;
        END $$""")
    conn.execute(sql.SQL("""
        CREATE OR REPLACE TRIGGER {n} BEFORE UPDATE OR DELETE ON {t}
        FOR EACH ROW EXECUTE FUNCTION audit_refuse_change()""").format(
        n=sql.Identifier(f"{TABLE}_no_change"), t=t))
    conn.execute(sql.SQL("""
        CREATE OR REPLACE TRIGGER {n} BEFORE TRUNCATE ON {t}
        FOR EACH STATEMENT EXECUTE FUNCTION audit_refuse_change()""").format(
        n=sql.Identifier(f"{TABLE}_no_truncate"), t=t))
    conn.commit()
    _ready.add(TABLE)


def _rows(conn: psycopg.Connection, analysis_id: str | None = None) -> list[dict]:
    query = sql.SQL("SELECT id, ts, actor, action, analysis_id, detail, prev_hash, hash FROM {t}").format(
        t=sql.Identifier(TABLE))
    params: tuple = ()
    if analysis_id is not None:
        query += sql.SQL(" WHERE analysis_id = %s")
        params = (analysis_id,)
    query += sql.SQL(" ORDER BY id")
    cols = ("id", "ts", "actor", "action", "analysis_id", "detail", "prev_hash", "hash")
    return [dict(zip(cols, r)) for r in conn.execute(query, params).fetchall()]


def append(
    action: str,
    analysis_id: str,
    detail: dict,
    actor: str = "system",
    precondition: Callable[[list[dict]], None] | None = None,
) -> dict:
    """
    Add one row to the end of the chain and return it.

    `precondition` runs after the lock is taken, on this analysis's existing rows, and may raise
    to refuse the write, so "is it already signed off?" and the write cannot interleave with
    another request. Raises psycopg.OperationalError if the database is down, and callers fail closed.

    Example: append("review.decided", aid, {"finding_id": "ai-0", "decision": "accept"},
                    actor="reviewer:J. Doe (unauthenticated)")
        -> {"id": 42, "hash": "9f2c…", "prev_hash": "11ab…", ...}
    """
    analysis_id = str(uuid.UUID(str(analysis_id)))  # normalized form, so the hash is stable
    with psycopg.connect(_dsn()) as conn:
        _ensure_schema(conn)
        with conn.transaction():
            # One writer at a time per table. Otherwise two rows could claim the same prev_hash.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (TABLE,))
            if precondition is not None:
                precondition(_rows(conn, analysis_id))
            last = conn.execute(sql.SQL("SELECT hash FROM {t} ORDER BY id DESC LIMIT 1").format(
                t=sql.Identifier(TABLE))).fetchone()
            prev_hash = last[0] if last else GENESIS
            ts = datetime.now(timezone.utc)
            row_hash = _row_hash(ts, actor, action, analysis_id, detail, prev_hash)
            row_id = conn.execute(
                sql.SQL("""INSERT INTO {t} (ts, actor, action, analysis_id, detail, prev_hash, hash)
                           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""").format(t=sql.Identifier(TABLE)),
                (ts, actor, action, analysis_id, Jsonb(detail), prev_hash, row_hash),
            ).fetchone()[0]
    return {"id": row_id, "ts": ts, "actor": actor, "action": action, "analysis_id": analysis_id,
            "detail": detail, "prev_hash": prev_hash, "hash": row_hash}


def entries_for(analysis_id: str) -> list[dict]:
    """Every row for one analysis, oldest first."""
    with psycopg.connect(_dsn()) as conn:
        _ensure_schema(conn)
        return _rows(conn, str(uuid.UUID(str(analysis_id))))


def created_since(since: datetime) -> list[dict]:
    """
    The detail of every `analysis.created` row written at or after `since`, oldest first.
    Used by the drift check (D-030). Detail holds counts and fingerprints, never document text.
    """
    with psycopg.connect(_dsn()) as conn:
        _ensure_schema(conn)
        rows = conn.execute(
            sql.SQL("SELECT detail FROM {t} WHERE action = 'analysis.created' AND ts >= %s ORDER BY id").format(
                t=sql.Identifier(TABLE)), (since,)).fetchall()
    return [r[0] for r in rows]


def verify_chain() -> dict:
    """
    Recompute every hash from the stored fields and check each row points at the one before.

    Example (clean):    {"ok": True,  "rows": 12, "first_bad_id": None, "head_hash": "9f2c…"}
    Example (tampered): {"ok": False, "rows": 12, "first_bad_id": 7,    "head_hash": "9f2c…"}
    `head_hash` is what RUNBOOK.md says to record off-box, so deleted newest rows show too.
    """
    with psycopg.connect(_dsn()) as conn:
        _ensure_schema(conn)
        rows = _rows(conn)
    prev = GENESIS
    for r in rows:
        expected = _row_hash(r["ts"], r["actor"], r["action"], r["analysis_id"], r["detail"], r["prev_hash"])
        if r["prev_hash"] != prev or r["hash"] != expected:
            return {"ok": False, "rows": len(rows), "first_bad_id": r["id"], "head_hash": rows[-1]["hash"]}
        prev = r["hash"]
    return {"ok": True, "rows": len(rows), "first_bad_id": None, "head_hash": prev}
