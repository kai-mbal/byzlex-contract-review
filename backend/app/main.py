# main.py [Python]
# What: The FastAPI application entry point. It creates the app and registers all routes.
# Why: uvicorn imports this module and serves it. Without it, there's no server.
# How it fits: Run with `uvicorn backend.app.main:app --reload` from the project root.

import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .routes import analyze, review
from .services import classifier, drift, monitoring, retrieval

log = monitoring.get_logger()
_REQUEST_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")  # a caller-supplied id is echoed into logs, so keep it inert


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Load the clause model and the embedding model at startup, so the first upload in a
    # demo doesn't pay ~8 seconds of loading.
    classifier._bundle()
    retrieval._embed("warm-up")
    yield


app = FastAPI(
    lifespan=lifespan,
    title="Byzlex Legal Intelligence API",
    description="Contract review: clause types, market comparison, playbook, rule findings, and Claude summary.",
    version="0.1.0",
)

# CORS: only the local demo page may call this API, opened as a file (the browser sends
# Origin "null") or served from localhost. Any other website is refused (L-09).
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^(null|http://(localhost|127\.0\.0\.1)(:\d+)?)$",
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.include_router(analyze.router)
app.include_router(review.router)


@app.middleware("http")
async def observe(request: Request, call_next):
    """Time and count every request, and write one JSON log line for it. → D-027"""
    supplied = request.headers.get("x-request-id", "")
    request_id = supplied if _REQUEST_ID.match(supplied) else uuid.uuid4().hex
    start = time.perf_counter()
    status = 500  # stays 500 if the handler raises something FastAPI did not turn into a response
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        elapsed = time.perf_counter() - start
        route = request.scope.get("route")
        path = route.path if route else "unmatched"
        monitoring.HTTP_REQUESTS.labels(path, request.method, str(status)).inc()
        monitoring.HTTP_SECONDS.labels(path).observe(elapsed)
        log.info("request", extra={"fields": {
            "request_id": request_id, "method": request.method, "route": path, "status": status,
            "duration_ms": round(elapsed * 1000, 1),
            "analysis_id": getattr(request.state, "analysis_id", None),
        }})


@app.get("/health")
def health():
    """Liveness: the process is up. Says nothing about its dependencies. /ready does."""
    return {"status": "ok", "service": "byzlex-legal-intel"}


@app.get("/ready")
def ready():
    """Readiness: can this instance serve an analysis right now? 503 names what is missing."""
    checks = {}
    try:
        psycopg.connect(retrieval._dsn(), connect_timeout=2).close()
        checks["postgres"] = "ok"
    except Exception as exc:
        checks["postgres"] = f"down ({type(exc).__name__})"
    try:
        classifier._bundle()
        checks["clause_model"] = "ok"
    except RuntimeError:
        checks["clause_model"] = "missing (run backend/scripts/07_train_segment_classifier.py)"
    checks["anthropic_key"] = "ok" if os.getenv("ANTHROPIC_API_KEY") else "missing"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse(status_code=200 if ok else 503, content={"ready": ok, "checks": checks})


# The page is served from here, not opened as a file: PDF.js ships as ES modules, and browsers
# refuse to load modules from file://. Same origin also means no CORS for the page. → D-028
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
app.mount("/app", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")


@app.get("/drift")
def drift_check(days: int = Query(30, ge=1, le=365)):
    """
    Do recent uploads still look like the contracts the clause model was measured on? → D-030
    Status: stable · watch · drift · insufficient_data. 503 if the baseline or database is missing.
    """
    try:
        return drift.check(days)
    except FileNotFoundError:
        return JSONResponse(status_code=503, content={
            "detail": "No drift baseline. Run python backend/scripts/08_quality_check.py"})
    except psycopg.OperationalError:
        return JSONResponse(status_code=503, content={"detail": "Audit database is not reachable."})


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/app/")


@app.get("/metrics")
def metrics():
    """Prometheus text format. Counts and timings only, no document content. → D-027"""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
