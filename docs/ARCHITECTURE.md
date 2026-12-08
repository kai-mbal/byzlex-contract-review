# Byzlex: Technical Architecture

**What this document is:** a factual report of what the system is made of and how it runs.
Structure, files, dependencies, versions, data shapes, pipeline steps, limits.

**What this document is not:** the place for reasoning. No rationale, no tradeoffs, no rejected
alternatives, no persuasion. Every "why" lives in `DECISIONS.md` and is referenced here by ID
(`→ D-004`). If a paragraph here argues rather than reports, it is in the wrong file.

**Companions:** `DECISIONS.md` (why) · `DATA.md` (corpora) · `SECURITY.md` (compliance target) ·
`KNOWN_BUGS.md` (defects) · `../RUNBOOK.md` (operations)

| Tag | Meaning |
|---|---|
| **BUILT** | Exists in this repo today. Verifiable by reading the code. Safe to demo, safe to claim. |
| **PLANNED** | Designed, not built. Never state as shipped. |

---

**1. REPO STRUCTURE (BUILT)**

```
byzlex-legal-intel/
├── backend/
│   ├── app/
│   │   ├── main.py                  FastAPI app, /health, /ready, /metrics, /drift, static page
│   │   ├── schemas.py               Pydantic models (the data contract)
│   │   ├── routes/analyze.py        POST /analyze, the analysis endpoint
│   │   ├── routes/review.py         Decisions, sign-off, audit read and verify (§7.8)
│   │   └── services/
│   │       ├── extractor.py         PDF/DOCX → plain text
│   │       ├── segmenter.py         Text → clauses with exact char offsets (§7.4)
│   │       ├── classifier.py        Loads saved model; clause → CUAD types + reliability (§7.5)
│   │       ├── clause_pipeline.py   segment → classify → Index A + playbook + rules, per clause
│   │       ├── playbook.py          Index B: playbook lookup by clause type (§8.3)
│   │       ├── risk_rules.py        Rule-based risk baseline, 23 clause rules + 5 missing-clause checks (§7.6)
│   │       ├── claude_service.py    3 Claude calls + date verification
│   │       ├── audit.py             Hash-chained, append-only audit log (§7.8)
│   │       ├── monitoring.py        Prometheus metrics, JSON logs (§7.9)
│   │       ├── drift.py             Drift check against the CUAD baseline (§7.12)
│   │       └── retrieval.py         Index A search + coverage gate (§8.2)
│   ├── scripts/
│   │   ├── 01_extract_pdf.py        Day-1 smoke test
│   │   ├── 02_split_corpus.py       CUAD → train/val/test manifest (D-006)
│   │   ├── 03_extract_clauses.py    Manifest → data/clauses/*.jsonl
│   │   ├── 04_build_index_a.py      Train clauses → pgvector + coverage table
│   │   ├── 05_train_classifier.py   Clause-type classifier, 3 models scored (§7.3)
│   │   ├── 06_eval_segmenter.py     Segmenter vs. attorney spans + baseline (§7.4)
│   │   ├── 07_train_segment_classifier.py  Deployed classifier, trained on segments (§7.5)
│   │   └── 08_quality_check.py      Re-scores the deployed model, writes drift baseline (§7.12)
│   └── tests/                       pytest: pipeline, rules, audit, monitoring, drift and more (99)
├── frontend/index.html              Contract Review page (markup), served at /app/ (§7.11)
├── frontend/styles.css              Brand + workspace layout, hand-written (D-029)
├── frontend/app.js                  Upload, review workspace, decisions, sign-off
├── frontend/viewer.js               Document view: render, locate, highlight (§7.10)
├── frontend/vendor/                 PDF.js, docx-preview, JSZip, fonts, copied in with licences
├── samples/                         Demo documents; ip_license/ = CUAD validation contract + synthetic red-flag PDF
├── uploads/                         Transient, deleted after each request
├── data/                            CUAD, clauses, models/ (gitignored); splits/, results/, playbook/ (tracked)
├── docker-compose.yml               Postgres 16 + pgvector, localhost:5433
└── docs/                            See companions above
```

Local Postgres + pgvector (Docker). No cloud. No authentication. 81 tests.

---

**2. DEPENDENCIES (BUILT)**

| Package | Pin | What it does | What we'd write without it |
|---|---|---|---|
| `fastapi` | 0.115.6 | HTTP routing, request validation, auto-generated API docs | Routing table, JSON parsing, validation, error handling |
| `uvicorn[standard]` | 0.34.0 | ASGI server | An HTTP server |
| `python-multipart` | 0.0.20 | Parses `multipart/form-data` uploads | A multipart parser |
| `pypdf` | 5.1.0 | PDF → text | A PDF parser |
| `python-docx` | 1.1.2 | DOCX → text | An OOXML/ZIP reader plus XML traversal |
| `anthropic` | 0.42.0 | Claude SDK: auth, retries, typed errors, prompt caching | HTTP client, retry/backoff, error taxonomy, streaming |
| `python-dotenv` | 1.0.1 | Loads `.env` into environment | ~15 lines of file parsing |
| `pytest` | 8.3.4 | Test runner | Assertion scripts and a results reporter |
| `sentence-transformers` | 3.3.1 | Clause text → 768-dim vector | Tokenizer, transformer forward pass, pooling |
| `psycopg[binary]` | 3.2.3 | Postgres driver | A wire-protocol client |
| `pgvector` | 0.3.6 | Registers the `vector` type with psycopg | Manual vector serialization on every query |

**Frontend:** hand-written CSS, fonts vendored (Rubik, DM Sans and Source Serif 4, all OFL). No third-party
request at run time. No build step, no `package.json`, no npm. → **D-010**, **D-029**

---

**3. RUNTIME CONFIGURATION (BUILT)**

| Setting | Value | Source |
|---|---|---|
| Model | `claude-sonnet-4-6` | `.env` → `ANTHROPIC_MODEL`, with an in-code default in `claude_service.py:19` |
| API | Anthropic first-party, direct | `claude_service.py` → **D-004** |
| Auth | `ANTHROPIC_API_KEY` | `.env`, gitignored |
| `max_tokens` | 4096 | `claude_service.py` |
| Prompt caching | `cache_control: ephemeral` on document block | → **D-007** |
| CORS | `allow_origins=["*"]` | `main.py` (demo only) |

---

**4. REQUEST FLOW (BUILT)**

```
Browser (frontend/index.html)
   │  POST multipart/form-data → http://localhost:8000/analyze
   ▼
routes/analyze.py
   │  content_type ∉ {PDF, DOCX}                        → 415
   │  > 20 MB                                           → 413
   │  first bytes ≠ %PDF- / PK\x03\x04                  → 415
   │  write bytes to uploads/<uuid>.<ext>
   ▼
services/extractor.py: extract_text()
   │  PDF  → pypdf → join text of every page
   │  DOCX → docx  → join every non-blank paragraph
   │  empty result                                      → 422
   ▼
services/clause_pipeline.py: analyze_clauses()
   │  segmenter.segment()      → Clause[] with char offsets
   │  classifier.classify()    → types ≥ threshold, each with validation F1
   │  retrieval.retrieve_comparables() on top *reliable* type only → tier + 3 neighbours
   │  playbook.playbook_for() on first predicted type the playbook covers
   │  risk_rules.check_clause() per clause; check_missing() once per contract
   │  every clause returned with a status (flagged / checked / no_checks / not_recognized) → D-023
   │  Postgres unreachable                              → 503
   ▼
services/claude_service.py: run_full_analysis()    model claude-opus-5-5, inference_geo us → D-022
   │  three calls in parallel threads; document = first content block, cacheable
   ├── get_summary()    → Claude call 1 → prose, 3–5 sentences
   ├── extract_dates()  → Claude call 2 → JSON array → DateExtraction[]
   └── extract_risks()  → Claude call 3 → JSON array → RiskFlag[] (licensor's side)
   │  stop_reason "refusal" (after server-side fallback) → 502
   ▼
verify_snippets()   dates and risks
   │  each source_snippet must appear in extracted text (case + whitespace normalized)
   │  no match → item dropped, drop count returned    → D-008
   ▼
clause_pipeline.attach_risks()   verified risks only
   │  quote located once, inside one clause → risk.clause_index, clause status → flagged
   │  quote found twice or crossing clauses  → clause_index null (general list) → D-023
   ▼
AnalysisResult → JSON → browser renders summary + clauses + dates + risks
   ▲
   └── finally: uploads/<uuid> deleted, always, even on error
```

---

**5. DATA CONTRACT (BUILT)**

`backend/app/schemas.py`. Changing these breaks the UI.

| Model | Fields |
|---|---|
| `DateExtraction` | `label`, `date` (str → **D-009**), `source_snippet`, `confidence`, `verified` |
| `RiskFlag` | `description`, `severity`, `category` (closed set of six), `source_snippet`, `clause_index` (nullable, set by `attach_risks()` only) |
| `ClauseTypeLabel` | `clause_type`, `confidence`, `validation_f1`, `reliable` |
| `MarketNeighbour` | `contract_id`, `text`, `similarity` |
| `MarketComparison` | `clause_type`, `n_contracts`, `tier` (market / limited / insufficient), `framing`, `neighbours[]` |
| `PlaybookEntry` | `id`, `position` (preferred / fallback / unacceptable), `text`, `note` |
| `RuleFinding` | `rule_id`, `clause_type`, `severity`, `finding`, `playbook_ref`, `evidence`, `evidence_start`, `evidence_end` (evidence null for missing clauses) |
| `ClauseResult` | `index`, `text`, `char_start`, `char_end`, `types[]` (empty when not recognized), `market` (nullable), `playbook_type`, `playbook[]`, `findings[]`, `status` |
| `AnalysisResult` | `document_name`, `summary`, `dates[]`, `risks[]`, `processing_time`, `unverified_dates_dropped`, `clauses[]`, `segments_total`, `missing_clauses[]`, `playbook_version`, `playbook_status` |

---

**6. KNOWN LIMITATIONS (BUILT)**

Accepted, not unnoticed. Rationale for accepting them: → **D-014**.

| # | Area | Limitation |
|---|---|---|
| ~~L-01~~ | Correctness | **Closed 2026-10-15.** Risk quotes verified like dates. Failures dropped and counted (`unverified_risks_dropped`). |
| L-02 | Correctness | **Narrowed 2026-10-15.** Matching now ignores case and collapses whitespace. Hyphenation artifacts (`Jan- uary 3`) still cause false drops. |
| L-03 | Correctness | `_parse_json_list()` is hand-rolled. A parse failure logs and returns `[]`, surfacing as "none found". |
| L-04 | Input | Scanned/image-only PDFs return nothing. `pypdf` reads text layers, not OCR. Returns 422. |
| ~~L-05~~ | Input | **Closed 2026-10-15.** First bytes must match the claimed type (`%PDF-` / `PK\x03\x04`) → 415. |
| ~~L-06~~ | Input | **Closed 2026-10-15.** 20 MB limit → 413. |
| L-07 | Operational | `extract_text()` and `run_full_analysis()` are synchronous inside an `async` handler. One document at a time. (The three Claude calls inside now run in parallel threads.) |
| ~~L-08~~ | Operational | **Closed 2026-10-15.** Missing key raises a `RuntimeError` naming the fix. |
| ~~L-09~~ | Operational | **Closed 2026-10-15.** Origins limited to `null` (file://) and localhost. |
| L-10 | Versions | `anthropic` pinned at 0.42.0 (0.x). 1.x has shipped. Newer request fields (`fallbacks`, `inference_geo`) are sent via `extra_body`. |
| ~~L-11~~ | Versions | **Closed 2026-10-15.** Default `claude-opus-5-5` → D-022. |
| L-12 | Scope | No persistence. Close the browser, the analysis is gone. |
| L-13 | Scope | No auth, no tenancy. **Audit log built 2026-12-08** (§7.8). Reviewer names are unauthenticated. |
| L-14 | Scope | Frontend hardcodes `http://localhost:8000`. |
| L-15 | Correctness | Risk rules do not know which named party ("JHU", "Company") is the client. Findings are worded neutrally. |
| L-16 | Correctness | Rule findings have no measured accuracy on real contracts (no risk labels, see O-005). |

---

**7. CONTRACT REVIEW TARGET PIPELINE (PLANNED)**

Design rationale: → **D-005**. Corpora: `DATA.md`. Nothing below is built.

```
PDF / DOCX
    │
    ▼
[1] Text extraction ............ pypdf / python-docx ......... BUILT
    ▼
[2] Clause segmentation ........ rule-based splitter ......... BUILT (§7.4)
    │   → clause spans with char offsets (the spine: every claim traces to one)
    ▼
[3] Named entity recognition ... spaCy ....................... NEW
    │   → parties, dates, money, durations, jurisdictions
    ▼
[4] Clause type classification . TF-IDF + sklearn ............ BUILT (§7.5)
    │   → one of N CUAD clause types per span
    ▼
[5] Feature assembly ........... pandas + Pandera ............ NEW
    │   → type, entity counts, cap present, cap amount, mutual vs.
    │     unilateral, negation flags, length, document position
    ▼
[6] Risk scoring ............... XGBoost + SHAP .............. NEW (gated by O-005)
    │   interim: rule-based baseline ............................ BUILT (§7.6)
    │   → per-clause risk score, SHAP feature attribution, aggregate score
    ▼
[7] Retrieval .................. Postgres + pgvector ......... INDEX A BUILT (§8)
    │   → nearest market-baseline clause + nearest firm-playbook clause (§8)
    ▼
[8] Explanation ................ Claude ...................... ADAPT
    │   in:  clause text + score + SHAP features + retrieved comparators
    │   out: prose
    │   CONSTRAINT: Claude never modifies the score → D-005
    ▼
[9] Verification ............... verify_dates() generalized .. EXTEND
    │   → every quoted span must appear verbatim in source; failures dropped
    ▼
AnalysisResult → JSON → UI
```

**7.1 PLANNED STACK ADDITIONS**

| Layer | Choice | Local cost | Rationale |
|---|---|---|---|
| Segmentation | Rule-based splitter | $0 | D-005 |
| NER | spaCy | $0 | D-005 |
| Embeddings | `sentence-transformers` (local) | $0 | D-005 |
| Clause classifier | scikit-learn logistic regression, multi-label (§7.3) | $0 | D-016 |
| Risk model | XGBoost | $0 | D-012 |
| Explainability | SHAP | $0 | D-012 |
| Storage + retrieval | Postgres + pgvector (Docker Compose) | $0 | D-011 |
| Data validation | Pandera | $0 | D-005 |
| Experiment tracking | MLflow (local) | $0 | D-005 |
| Tests | pytest | $0 | n/a |
| LLM | Anthropic API direct | tokens only | D-004 |

**7.3 CLAUSE CLASSIFIER AS BUILT, 2026-10-01 → D-016**

| Item | Value |
|---|---|
| Script | `backend/scripts/05_train_classifier.py` |
| Task | Multi-label: 37 one-vs-rest yes/no classifiers |
| Data | 6,126 train / 1,348 validation clauses (multi-type rows merged), test sealed |
| Classifier | `LogisticRegression(class_weight="balanced", max_iter=1000)` |
| Results | `data/results/classifier_v1.json`, stamped with `splits_sha256` |
| Runtime | ~2 to 3 min CPU |

| Model | Features | Validation macro-F1 | Types at F1 = 0 |
|---|---|---|---|
| Majority | always "License Grant" | 0.005 | 36 |
| TF-IDF | word + word-pair scores, `min_df=2` | **0.672** | 0 |
| Embeddings | `all-mpnet-base-v2`, 768-dim | 0.504 | 1 |

Scored on attorney-drawn spans, not on segmenter output (§7.4).

**7.4 CLAUSE SEGMENTER AS BUILT, 2026-10-15**

| Item | Value |
|---|---|
| Module | `backend/app/services/segmenter.py` → `segment(text) -> list[Clause]` |
| Boundary | `ARTICLE`/`Section` + numeral, `1.`, `2.3`, `4.1.2`, at text/line start or after `. ; : ) "` or a capitalized heading |
| Not a boundary | Number followed by lowercase (`2.5 million`), or number after a reference word (`under Section 4.2`) |
| Merge | Segments under 6 words (headings) attach to the next clause |
| Split | Segments over 220 words cut at sentence ends |
| Fallback | No section numbers found → split on blank lines |
| Invariant | `text[char_start:char_end] == clause.text`, tested on all 510 CUAD contracts |
| Evaluation | `backend/scripts/06_eval_segmenter.py` → `data/results/segmenter_v1.json` |

| Segmenter | Split | Attorney spans fully contained | ≥80% contained | Median words |
|---|---|---|---|---|
| Rule-based | train (tuned on) | 96.3% | 97.3% | 80 |
| Rule-based | **validation** | **95.7%** | 97.4% | 81 |
| Fixed 80-word windows (baseline) | validation | 39.0% | 56.5% | 80 |

**7.5 CLAUSE CLASSIFIER AS DEPLOYED, 2026-10-15 → D-019**

| Item | Value |
|---|---|
| Script | `backend/scripts/07_train_segment_classifier.py` (~20s CPU) |
| Training data | 25,416 train segments (21,293 with no type): segmenter output labeled from attorney spans |
| Model | `TfidfVectorizer(1–2 grams, min_df=2)` → `OneVsRest(LogisticRegression(balanced))`, one pipeline |
| Artifact | `data/models/clause_classifier_v1.joblib` (58 MB, gitignored): model + type names + threshold + per-type F1 |
| Results | `data/results/segment_classifier_v1.json`, stamped with `splits_sha256` |
| Threshold | 0.7 (best validation macro-F1 of 0.5 / 0.6 / 0.7 / 0.8 / 0.9) |
| Reliability flag | type validation F1 < 0.5 → shown as "low reliability", never used for market comparison |

| Model, scored on validation segments | Macro-F1 | Precision | Recall |
|---|---|---|---|
| Trained on attorney spans only (05 style), threshold 0.5 | 0.429 | 0.32 | 0.76 |
| Trained on segments + negatives, threshold 0.5 | 0.505 | 0.47 | 0.76 |
| **Trained on segments + negatives, threshold 0.7 (deployed)** | **0.520** | **0.62** | **0.64** |

Types at F1 = 0 on segments: Most Favored Nation, Price Restrictions, Unlimited/All-You-Can-Eat-License.

**7.6 RULE-BASED RISK BASELINE AS BUILT, 2026-10-15 → D-021**

| Item | Value |
|---|---|
| Module | `backend/app/services/risk_rules.py` |
| Perspective | Licensor (D-018). Rules do not know which named party is the client (L-15) |
| Clause rules | 23 regex rules (R01 to R23) over 15 clause types, firing only on the clause's predicted types |
| Whitespace | Rules match a whitespace-collapsed copy, and a position map returns exact offsets in the original |
| `unless` | Cancelling pattern. `unless_anywhere=True` searches the whole contract (R12 survival, R13 audit cost, R15 consequential damages) |
| Missing-clause checks | Audit Rights (high), Insurance, Cap On Liability, Anti-Assignment (medium), Governing Law (low), worded "not detected" |
| Evidence | `evidence` = exact regex match, `evidence_start/end` = absolute offsets in the contract |
| Test set | The playbook: all 15 unacceptable entries fire ≥1 rule, and all 15 preferred entries fire none (`test_risk_rules.py`) |
| Accuracy on real contracts | **Not measured**: no risk labels exist (O-005) |

**7.7 CLAUSE COVERAGE VIEW AS BUILT, 2026-10-29 → D-023**

| Status | Set when | UI label |
|---|---|---|
| `flagged` | ≥1 rule finding, or ≥1 AI risk pinned to the clause | Flagged |
| `checked` | Typed, ≥1 type in `TYPES_WITH_RULES`, no rule fired | Checked · no findings |
| `no_checks` | Typed, but no type has a rule | No checks for this type |
| `not_recognized` | No type above threshold, so nothing ran | Not recognized · read it yourself |

| Item | Value |
|---|---|
| Clauses returned | All segments (`len(clauses) == segments_total`), document order |
| Risk placement | `attach_risks()`: whitespace-collapsed, case-insensitive search requiring a unique match within one clause's offsets |
| UI | Status badge + tooltip per clause. AI risks inline with an **AI** tag. "Show flagged clauses only" filter. AI Risk Review lists unplaced risks only, with placed/unplaced counts |
| Measured 2026-10-29 | Synthetic: 17 clauses, 19/19 risks placed. JHU: 59 clauses → 23 flagged · 10 checked · 1 no checks · 25 not recognized, 26/26 risks placed |
| Tests | `test_risk_mapping.py` (4, no DB) and `test_clause_pipeline.py::test_status_says_what_ran` |

**7.8 AUDIT LOG AND HUMAN REVIEW AS BUILT, 2026-12-08 → D-026**

| Item | Value |
|---|---|
| Code | `backend/app/services/audit.py`, `backend/app/routes/review.py`, `backend/tests/test_audit.py` |
| Table | `audit_log` (Postgres, same container as Index A), created on first write |
| Columns | `id`, `ts`, `actor`, `action`, `analysis_id`, `detail` (JSONB), `prev_hash`, `hash` |
| Hash | SHA-256 of canonical JSON of (ts, actor, action, analysis_id, detail, prev_hash). First row's prev = 64 zeros |
| Write guard | Trigger refuses UPDATE / DELETE / TRUNCATE, and an advisory lock serializes appends |
| Fail mode | Audit write fails → `/analyze` returns 503, result withheld |

| Action | Written by | `detail` |
|---|---|---|
| `analysis.created` | `POST /analyze` | `document_sha256`, `bytes`, `content_type`, `model`, `playbook_version`, `segments_total`, `finding_ids`, `unverified_dropped` |
| `review.decided` | `POST /analyses/{id}/decisions` | `finding_id`, `decision` (accept / reject / edit), `note`, `edited_text` |
| `review.signed_off` | `POST /analyses/{id}/signoff` | `note`, `decisions` (counts) |

| Endpoint | Returns | Refuses |
|---|---|---|
| `POST /analyses/{id}/decisions` | `audit_id`, `hash` | 404 unknown analysis · 422 finding not in analysis / edit without text · 409 signed off |
| `POST /analyses/{id}/signoff` | decision counts | 409 any finding undecided · 409 already signed off |
| `GET /analyses/{id}/audit` | every row for the analysis | 404 unknown analysis |
| `GET /audit/verify` | `ok`, `rows`, `first_bad_id`, `head_hash` | None |

Finding ids: `ai-N` (AI risk), `rule-c{clause}-{rule}-{n}`, `missing-{rule}-{n}`. Actor: `system` or `reviewer:{name} (unauthenticated)`.

| UI (`frontend/app.js`) | Behaviour |
|---|---|
| Sign-off box (rail foot) | Reviewer name, progress bar, `n of N decided · k left`, Sign off (disabled until N of N), Next undecided, Verify audit log |
| Detail panel, per finding | Accept · Reject · Edit (textarea). `✓ … · logged` shown only after the server records it. Next undecided → |
| Document tab | Same Accept · Reject · Edit in a bar above the document |
| After sign-off | All controls disabled, server refusals shown verbatim |

**7.9 MONITORING AS BUILT, 2026-12-08 → D-027**

| Endpoint | Returns |
|---|---|
| `GET /health` | Liveness: `{"status": "ok"}` |
| `GET /ready` | 200 / 503 with `checks`: `postgres`, `clause_model`, `anthropic_key` |
| `GET /metrics` | Prometheus text format |

| Metric | Type | Labels |
|---|---|---|
| `byzlex_http_requests_total` | counter | `route` (path pattern), `method`, `status` |
| `byzlex_http_request_seconds` | histogram | `route` |
| `byzlex_analyses_total` | counter | `outcome`: ok · rejected_input · claude_error · dependency_down · error |
| `byzlex_analysis_stage_seconds` | histogram | `stage`: extract · clauses · claude · audit |
| `byzlex_claude_calls_total` | counter | `outcome`: ok · refusal · error |
| `byzlex_claude_tokens_total` | counter | `kind`: input · output · cache_read · cache_write |
| `byzlex_verification_returned_total` / `_dropped_total` | counter | `kind`: dates · risks |
| `byzlex_classifier_top_probability` | histogram | None (one observation per segment) |
| `byzlex_clauses_total` | counter | `status` (D-023) |
| `byzlex_audit_write_failures_total` | counter | `action` |

| Log line (stdout, one JSON object per request) |
|---|
| `ts`, `level`, `logger`, `msg`, `request_id`, `method`, `route`, `status`, `duration_ms`, `analysis_id`, plus `exc_type` on errors |

`X-Request-ID` is echoed if it matches `[A-Za-z0-9-]{1,64}`, otherwise generated. Code: `backend/app/services/monitoring.py`, middleware in `main.py`, tests `backend/tests/test_monitoring.py`.

**7.10 DOCUMENT VIEW AS BUILT, 2026-12-08 → D-028**

| Item | Value |
|---|---|
| Code | `frontend/viewer.js` (module, `window.byzViewer`). Document tab + glue in `frontend/app.js` |
| Served at | `http://localhost:8000/app/` (`/` redirects), StaticFiles mount in `main.py` |
| PDF | PDF.js 6.5.438: canvas + text layer per page, `isEvalSupported: false` |
| DOCX | docx-preview 0.4.1 + JSZip 3.10.2, with every `<a href>` removed after render |
| Source of the file | The `File` already in the browser, no new request |
| Match | Both sides reduced to letters + digits (NFKC, lower-case). Quote searched inside its clause first |
| Statuses | exact · multiple (all highlighted) · anchored (first/last 60 chars) · not_found (nothing drawn) |
| Highlight | Absolutely positioned boxes over the text, merged per line and redrawn on resize |
| Triggers | "View in document" on a finding, a clause, or a critical date. Document tab (open / close at will) |

| Locate rate (2026-12-08, no Claude calls) | Clauses | Rule quotes |
|---|---|---|
| Synthetic PDF (`samples/ip_license/`) | 17 / 17 exact | 16 / 16 exact |
| JHU DOCX (`samples/ip_license/`) | 59 / 59 exact | 1 / 1 exact |
| 10 CUAD validation PDFs, original SEC filings | 646 exact · 6 multiple · 2 not found (both bare page numbers) of 652 | 8 exact · 13 multiple of 21 |

**7.11 CONTRACT REVIEW WORKSPACE AS BUILT, 2026-12-08 → D-029**

```
┌ Byzlex · by Byzantium ─ Contract Review ─ Case Intelligence (soon) ─ Legal Research (soon) ─ [file] [New review] ┐
├───────────────┬───────────────────────────────────────────┬───────────────────────────────────────┤
│ FINDINGS      │ title · analyzed in Ns · N clauses         │ [DETAIL] [DOCUMENT]          Close ✕  │
│ All·High·Med· │ ┌Findings┐┌High┐┌Clauses flagged┐┌Decided┐ │ § 3.1 · High severity · Rule R05      │
│ Low·Undecided │ Summary (AI)                               │ finding text                          │
│ § 2 · High  ○ │ Clause review: flagged cards; clean runs   │ In the document: clause, quote marked │
│ § 3 · High  ✓ │   collapsed to one line                    │ Your decision: Accept Reject Edit     │
│ …             │ Not tied to one clause                     │ Why flagged · Firm playbook · Market  │
│ SIGN-OFF      │ Critical dates (View in document)          │ (Document tab: decision bar + viewer) │
└───────────────┴───────────────────────────────────────────┴───────────────────────────────────────┘
```

| Item | Value |
|---|---|
| Files | `frontend/index.html` (markup), `styles.css`, `app.js`, `viewer.js` |
| Columns | 300 px rail · flexible centre · max(400 px, 42%) detail. Each scrolls on its own. Stacks below 980 px |
| Panes | Rail and detail close independently (`«` / `»`, or Findings · Detail in the top bar). A closed column takes no width. Detail reopens on any clause, finding or "View in document" click. Both closed: review centred at max 1100 px. Findings button shows `decided/total` |
| Brand | `#3D0066` royal, `#2A0047` header, `#C9A84C` gold rule, `#F8F6F3` ivory page |
| Type | Rubik (headings), DM Sans (UI), Source Serif 4 (contract text, summary), all in `frontend/vendor/fonts/`, OFL |
| Rail order | Severity (high → low), then document order. Filters: All · High · Medium · Low · Undecided |
| Section label | Leading number of the clause text (`§ 3.1`), else `Clause n` |
| Clean clauses | Consecutive non-flagged clauses collapse to one line with the "not recognized" count |
| Clause text display | Single line breaks joined, blank lines kept. Search and verification use the original text |
| Clicks | One delegated handler on `data-act` attributes. No inline handlers carry document text or ids |
| Off-origin requests | None (checked in a full headless review, 2026-12-08) |

**7.12 QUALITY AND DRIFT CHECKS AS BUILT, 2026-12-08 → D-030**

| Item | Value |
|---|---|
| Quality check | `backend/scripts/08_quality_check.py`, about 5 s, exit 0 pass or 1 fail |
| Compares | Macro F1, micro precision, micro recall at the deployed threshold against `data/results/segment_classifier_v1.json`, tolerance 0.02. Every type published as reliable (F1 0.5 or above) must stay at 0.5 or above. Model `splits_sha256` must match the manifest. |
| Writes | `data/results/quality_check.json` (this run), `data/results/drift_baseline_v1.json` |
| Last run, 2026-12-08 | PASS. Macro F1 0.520, precision 0.618, recall 0.644, identical to published |
| Drift signal | Highest type probability per clause, counted in ten bands with edges 0.0, 0.1 to 1.0 (`classifier.band_counts`) |
| Recorded where | `confidence_bands` in each `analysis.created` audit row. Counts only. |
| Baseline | 5,517 CUAD validation segments. 84.8% fall below the 0.7 label threshold. |
| Endpoint | `GET /drift?days=30` (1 to 365) |
| Verdict | `insufficient_data` under 300 clauses, else PSI under 0.10 `stable`, under 0.25 `watch`, else `drift` |
| Also returned | Analyses and clauses counted, live and baseline band shares, live and baseline share below the label threshold |
| Errors | 503 when the baseline file or the audit database is missing |
| Tests | `backend/tests/test_drift.py` (6) |

| Sample check, 2026-12-08, no Claude calls | Clauses | PSI | Below threshold |
|---|---|---|---|
| Synthetic patent license | 17 | 2.85 | 35% |
| JHU license (CUAD validation) | 59 | 0.78 | 59% |
| Both together | 76 | n/a, under 300 | n/a |

**7.2 DEFERRED**

| Deferred | Gate |
|---|---|
| SageMaker (training + endpoints) | Client data that cannot sit on a laptop → D-003 |
| Bedrock | Data-residency requirement → O-002 |
| Textract / OCR | L-04 becomes blocking |
| Terraform / AWS | Client commits to a trial → D-003 |
| PyTorch / TensorFlow | A use case `sentence-transformers` cannot cover |
| Fine-tuned legal LLM | None (wrong problem: the gap is scoring, not generation) |

---

**8. RETRIEVAL INDEXES (BOTH BUILT)**

Two indexes, two questions, two sources. Neither is the model's training set. → **D-013**

| Index | Question it answers | Source today | Source with a client | Labels needed |
|---|---|---|---|---|
| **A: Market baseline** | "How does this clause compare to how the market writes it?" | CUAD **training split** clause spans, embedded and grouped by clause type | + EDGAR bulk contracts | None |
| **B: Firm playbook** | "How does this compare to what *your firm* requires?" | Hand-authored: ~12 to 15 clause types × 3 variants (preferred / fallback / unacceptable) ≈ 45 clauses | The client's executed contracts and templates | None |

**Corpus separation rule (binding):** the retrieval index is built **only** from the CUAD
training split. Test-split contracts are never indexed. → **D-006**

**8.3 INDEX B AS BUILT, 2026-10-15 → D-020**

| Item | Value |
|---|---|
| File | `data/playbook/ip_license_licensor_v1.json` (tracked) |
| Contract type / side | Patent / technology license, licensor (D-018) |
| Entries | 45 = 15 clause types × preferred / fallback / unacceptable, each with a licensor-side `note` |
| Clause types | License Grant, Non-Transferable License, Anti-Assignment, Revenue/Profit Sharing, Minimum Commitment, Audit Rights, Cap On Liability, Uncapped Liability, Insurance, Termination For Convenience, Expiration Date, Governing Law, Ip Ownership Assignment, Covenant Not To Sue, Irrevocable Or Perpetual License |
| Status | **Draft: written by Claude, not attorney-reviewed.** Status string rendered in the UI |
| Lookup | By clause type, in memory. No embeddings, no database |

**8.1 INDEX A AS BUILT, 2026-09-09**

| Item | Value |
|---|---|
| Table | `index_a_clauses` in Postgres 16 + pgvector (`pgvector/pgvector:pg16`) |
| Host | Docker Compose, `localhost:5433`, named volume `byzlex_pgdata` |
| Rows | 6,911 clauses from 335 training contracts, 37 clause types |
| Embedding model | `sentence-transformers/all-mpnet-base-v2`, 768-dim, normalized, CPU |
| Chunking | None: one row per CUAD clause span → `DATA.md` Part 2 |
| ANN index | HNSW, `vector_cosine_ops`, built after insert |
| Build time | ~57s on CPU |

| Column | Type | Note |
|---|---|---|
| `clause_id` | TEXT PK | `{contract_id}__{clause_type}__{position}` |
| `contract_id` | TEXT | CUAD `title` |
| `clause_type` | TEXT | One of 37, indexed |
| `split` | TEXT | `CHECK (split = 'train')`: D-006 enforced in the schema |
| `text` | TEXT | Verbatim clause span |
| `char_start` / `char_end` | INTEGER | Offsets into the source contract → **D-005** |
| `word_count` | INTEGER | |
| `embedding` | `vector(768)` | |

**Pipeline:** `02_split_corpus.py` → `manifest_v1.json` → `03_extract_clauses.py` →
`data/clauses/*.jsonl` → `04_build_index_a.py` → `index_a_clauses`.

**Leakage enforcement, three layers:** the builder reads only `train_clauses.jsonl`, it raises if
any row's `split` is not `train`, and the table's `CHECK` constraint rejects the row at the database.
Verified by `backend/tests/test_index_a.py`.

**8.2 COVERAGE GATE, 2026-10-01 → D-015**

| Item | Value |
|---|---|
| Table | `index_a_coverage` (`clause_type` PK, `n_clauses`, `n_contracts`), rebuilt by `04_build_index_a.py` |
| Function | `retrieve_comparables(text, clause_type, k=5)` in `backend/app/services/retrieval.py` |
| Returns | `Comparables`: `clause_type`, `n_contracts`, `tier`, `framing`, `neighbours`, `can_compare` |
| Unknown type | `n_contracts = 0`, tier `insufficient`, no neighbours |

| Tier | Distinct contracts | Types today | `can_compare` | Framing |
|---|---|---|---|---|
| `market` | ≥ 100 | 13 | True | "Compared against {n} contracts in the market reference set." |
| `limited` | 30 to 99 | 16 | False | "Based on {n} comparable contracts, shown as examples only, not as a norm." |
| `insufficient` | < 30 | 8 | False | "Too few comparable contracts ({n}) to assess how this clause compares." |

Verified by `backend/tests/test_retrieval.py`.

Retrieval grounds the *explanation* (step 8). It does not evaluate the model.
Model evaluation is a held-out labeled test split (see `DATA.md`).

---

**9. RUNNING IT LOCALLY (BUILT)**

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # paste your Anthropic API key

docker compose up -d          # Postgres + pgvector (Index A)

# Terminal 1: backend (~20 s startup: loads clause model + embedding model)
uvicorn backend.app.main:app --reload

# Browser: page is served by the backend (D-028)
open http://localhost:8000/
```

| Check | Expected |
|---|---|
| `curl localhost:8000/health` | `{"status":"ok",...}` |
| `http://localhost:8000/docs` | FastAPI interactive docs |
| Drop a file from `samples/ip_license/` | Clause review + summary + dates + risks in 20 to 60 s |
| Full runbook | `RUNBOOK.md` |
