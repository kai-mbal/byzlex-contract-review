# monitoring.py [Python]
# What: Every metric Byzlex exposes at /metrics, plus the one-JSON-line-per-request log format.
# Why: An operator has to see latency, errors, Claude spend and hallucination pressure without
#      reading contracts. Nothing here records document text or filenames. → D-027
# How it fits: main.py adds the request middleware and /metrics. analyze.py, claude_service.py,
#      classifier.py and audit-writing routes record into the metrics defined below.

import json
import logging
import sys
from datetime import datetime, timezone

from prometheus_client import Counter, Histogram

# ── HTTP ─────────────────────────────────────────────────────────────────────
# `route` is the path pattern ("/analyses/{analysis_id}/decisions"), never the real path:
# one series per analysis would grow without bound.
HTTP_REQUESTS = Counter("byzlex_http_requests_total", "HTTP requests", ["route", "method", "status"])
HTTP_SECONDS = Histogram("byzlex_http_request_seconds", "HTTP request duration", ["route"],
                         buckets=(0.05, 0.25, 1, 5, 15, 30, 60, 90, 120, 180))

# ── /analyze pipeline ────────────────────────────────────────────────────────
STAGE_SECONDS = Histogram("byzlex_analysis_stage_seconds", "Time per /analyze stage", ["stage"],
                          buckets=(0.1, 0.5, 1, 2, 5, 10, 20, 40, 60, 90, 120))
ANALYSES = Counter("byzlex_analyses_total", "Analyses by outcome", ["outcome"])

# ── Claude ───────────────────────────────────────────────────────────────────
CLAUDE_CALLS = Counter("byzlex_claude_calls_total", "Claude API calls", ["outcome"])
CLAUDE_TOKENS = Counter("byzlex_claude_tokens_total", "Claude tokens billed", ["kind"])

# Hallucination pressure: of the items Claude returned, how many quoted text that is not in
# the document. rate = dropped / returned. A rising rate is a model or prompt regression.
VERIFY_RETURNED = Counter("byzlex_verification_returned_total", "Dates/risks Claude returned", ["kind"])
VERIFY_DROPPED = Counter("byzlex_verification_dropped_total", "Dates/risks dropped as unverifiable", ["kind"])

# ── Clause model (input to the drift check) ──────────────────────────────────
CLASSIFIER_TOP_PROB = Histogram("byzlex_classifier_top_probability", "Highest type probability per segment",
                                buckets=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0))
CLAUSE_STATUS = Counter("byzlex_clauses_total", "Clauses by coverage status (D-023)", ["status"])

# ── Audit ────────────────────────────────────────────────────────────────────
AUDIT_WRITE_FAILURES = Counter("byzlex_audit_write_failures_total", "Audit appends that failed", ["action"])


class JsonFormatter(logging.Formatter):
    """One JSON object per line, so CloudWatch Logs Insights or `jq` can query fields directly."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["exc_type"] = record.exc_info[0].__name__  # type only: messages can quote documents
        return json.dumps(entry)


def get_logger() -> logging.Logger:
    log = logging.getLogger("byzlex")
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False
    return log
