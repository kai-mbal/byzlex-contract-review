# Byzlex Contract Review runbook

How to start, check, watch and recover the local reference build. Commands run from the repository root. The service listens on port 8000 and Postgres on port 5433.

**START**

```bash
docker compose up -d                  # Postgres + pgvector
source venv/bin/activate
python -m pytest backend/tests -q     # optional, about 1 minute, needs Postgres
uvicorn backend.app.main:app          # wait about 20 seconds for the models to load
```

Then check that it is ready and open the app:

```bash
curl -s localhost:8000/health         # {"status":"ok"} means the process is up
curl -s localhost:8000/ready          # 200 and every check "ok" means it can serve an analysis
open http://localhost:8000/
```

**STOP**

Stop uvicorn with Ctrl+C. Stop the database with `docker compose stop`. Use `docker compose down` only if you mean to remove the container. The data volume, including the audit log, is kept unless you add `-v`, which deletes it permanently.

**READINESS CHECKS**

`GET /ready` returns 503 and names what is missing.

| Check | Not ok means | Fix |
|---|---|---|
| `postgres` | The database is not reachable | `docker compose up -d`, then confirm `POSTGRES_*` in `.env` match |
| `clause_model` | The trained clause model is missing | `python backend/scripts/07_train_segment_classifier.py` |
| `anthropic_key` | `ANTHROPIC_API_KEY` is not set | Add it to `.env` and restart uvicorn |

**WHAT TO WATCH**

Metrics are served at `GET /metrics` in Prometheus format. Each request also writes one JSON log line to stdout with its request ID, route, status, duration and analysis ID. Logs never contain document text or file names.

| Signal | Metric | Investigate when |
|---|---|---|
| Analyses failing | `byzlex_analyses_total` by `outcome` | Anything other than `ok` and `rejected_input` appears |
| Claude errors or refusals | `byzlex_claude_calls_total` by `outcome` | More than 1 in 20 calls is not `ok` |
| Quotes failing verification | `byzlex_verification_dropped_total` against `_returned_total` | More than 10% of risks or dates dropped over a day |
| Slow analyses | `byzlex_analysis_stage_seconds` by `stage` | The `claude` stage regularly over 90 seconds |
| Audit writes failing | `byzlex_audit_write_failures_total` | Any value above zero |
| Unfamiliar documents | `GET /drift` (see Drift check below) | Status is `watch` or `drift` |
| Clauses left unrecognised | `byzlex_clauses_total` by `status` | `not_recognized` grows as a share of all clauses |

Metrics reset when the process restarts. Nothing alerts automatically yet. In the target deployment these signals feed CloudWatch alarms (`docs/SECURITY.md`).

**AUDIT LOG**

Check the hash chain at any time, from the app (Verify audit log) or the command line:

```bash
curl -s localhost:8000/audit/verify
```

`"ok": true` means every row links correctly to the one before it. Write down the `head_hash` and row count somewhere outside this machine after each review session (a ticket, an email to yourself, a signed note). The chain proves rows were not altered or removed from the middle. Only a head hash kept elsewhere proves the newest rows were not removed from the end.

If verify reports `"ok": false`:

1. Stop using the service for review work. Do not delete or repair any rows.
2. Note the reported `first_bad_id` and the time.
3. Take a copy of the database before anything else changes it: `docker compose exec db pg_dump -U byzlex byzlex > audit_incident_$(date +%Y%m%d).sql`
4. Compare the head hash you last recorded with the rows in the copy to find what changed.
5. Analyses signed off before the broken row can still be relied on. Anything after it must be reviewed again.

**COMMON FAILURES**

| Symptom | Likely cause | Action |
|---|---|---|
| Upload returns 415 | Not a real PDF or DOCX, or the file type and content do not match | Re-save the document as PDF or DOCX |
| Upload returns 422 | No extractable text. Usually a scanned, image-only PDF | OCR is not supported yet. Use a text PDF or the Word original |
| Upload returns 413 | File over 20 MB | Split the document or remove embedded images |
| Upload returns 502 | Claude call failed | Check the key, account credit and the Anthropic status page, then retry |
| Upload returns 503 | Postgres is down, or the audit log could not be written, so the result was withheld | `docker compose up -d`, check `/ready`, retry |
| Sign-off button stays disabled | A finding has no decision | Use Next undecided in the findings panel |
| Document tab says it needs the page served by the backend | The page was opened as a file | Open `http://localhost:8000/` instead |
| A clause shows "Couldn't locate this in the document view" | The text differs between extraction and the rendered file, or the clause is a page number | Read the document directly. The review text on the left is still correct. |

**QUALITY CHECK**

Run after any retraining, after a dependency upgrade, and before a demo:

```bash
python backend/scripts/08_quality_check.py     # about 5 seconds, needs data/CUADv1.json
```

It re-scores the deployed clause model on the CUAD validation set and compares it with the numbers published in `README.md`.

| Result | Meaning | Action |
|---|---|---|
| `PASS` | Macro F1, precision and recall are within 0.02 of the published numbers, no reliable type lost its status, and the model matches the recorded split | Nothing to do |
| `FAIL` with a metric | The model scores worse than what is published | Do not use it. Restore the previous `data/models/clause_classifier_v1.joblib` or retrain from the recorded split |
| `FAIL` with a type name | A type the app marks reliable no longer is, so market comparisons for it would mislead | Same as above |
| `FAIL` with "different split" | The model was trained on a split other than `data/splits/manifest_v1.json` | Retrain with `07_train_segment_classifier.py`. Never edit the manifest to match. |

Each run writes `data/results/quality_check.json` and refreshes the drift baseline.

**DRIFT CHECK**

```bash
curl -s "localhost:8000/drift?days=30"
```

It compares how confident the clause model was on contracts uploaded in the last 30 days with how confident it was on CUAD validation contracts. Each analysis records these counts in the audit log, so the history survives restarts. Document text is never recorded.

| Status | Meaning | Action |
|---|---|---|
| `insufficient_data` | Fewer than 300 clauses in the window | Widen the window (`days=90`) or wait. One contract alone is not a trend. |
| `stable` | PSI under 0.10. Uploads look like the evaluation contracts. | Nothing to do |
| `watch` | PSI 0.10 to 0.25 | Compare `unrecognized_share` with the baseline. If more clauses go unrecognised, attorneys are reading more clauses unaided. Review a few recent analyses. |
| `drift` | PSI above 0.25. Uploads differ from the contracts the published numbers came from. | Treat clause types with extra caution and tell reviewers. Plan an attorney-labelled check on this kind of contract (`docs/DATA.md`) before relying on the published precision and recall for it. |

Drift does not mean the review is wrong. It means the published accuracy may not apply to these documents.
