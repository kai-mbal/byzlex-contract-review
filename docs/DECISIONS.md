# Byzlex: Decisions

**What this document is:** the reasoning. Every choice, why it was made, what was rejected and
on what grounds, and what it locks in. This is the argumentative file, and prose belongs here.

**What this document is not:** a description of the system. No file trees, no dependency pins,
no data shapes, no pipeline diagrams. Those live in `ARCHITECTURE.md`, which references decisions
here by ID. If a section here describes rather than justifies, it is in the wrong file.

**Companions:** `ARCHITECTURE.md` (what) · `DATA.md` (corpora) · `SECURITY.md` (compliance target)

| Prefix | Meaning |
|---|---|
| **D-0xx** | Decided. Governs engineering until explicitly reversed here. |
| **O-0xx** | Open. Not decided. Never stated as fact to a prospect. |
| **L-xx** | A limitation catalogued in `ARCHITECTURE.md` §6. |

---

**PRODUCT AND BUSINESS**

**D-001: BUILD THE THREE APPS SEQUENTIALLY, CONTRACT REVIEW FIRST**

**Date:** 2026-04-24
Contract Review has the tightest scope, the clearest ROI story ($1,500–3,000 per transaction),
and is demonstrable on a single document. Case Intelligence Hub and Legal Research follow.

**D-003: LOCAL DEMO FIRST, NO CLOUD INFRASTRUCTURE UNTIL A CLIENT ASKS FOR A TRIAL**

**Date:** 2026-09-08
The owner is the sole developer and fronts all cost. Infrastructure is provisioned when a client
commits to a trial, not before. Verified 2026-09-08: both AWS accounts are effectively empty
and total spend is ~$0.52/month. This is why SageMaker, Bedrock, Textract and Terraform are all
deferred in `ARCHITECTURE.md` §7.2. Locally they bill by the hour and teach nothing that MLflow
and Docker do not.

**D-018: DEMO TARGET IS IP LICENSE AGREEMENTS, DRAFTED FROM THE LICENSOR'S SIDE**

**Date:** 2026-10-15
The anchor client is a patent firm whose clients are inventors and patent owners: the party
that *grants* rights (licensor), not the party that receives them (licensee). Index B, the
playbook, and the rule-based risk baseline are written from the licensor's perspective by
default. This partially answers O-005: a risk label is measured from the side of the party the
firm represents. A "we represent" setting keeps licensee-side review possible later, but
licensee-side preferred language is not authored for the demo.

---

**DEPLOYMENT AND INFRASTRUCTURE**

**D-002: DEPLOYMENT MODEL IS OPTION C (BYZLEX-HOSTED, PER-CLIENT AWS MEMBER ACCOUNT)**

**Date:** 2026-04-24
Byzlex operates its own AWS Organization. Each client gets a dedicated member account with its
own VPC, database, buckets, and KMS keys.

- **Option A rejected** (deploy into the client's own account): operationally non-scalable past
  ~5 clients for a solo developer, since every update becomes N deployments into N environments. Law
  firms generally lack the IT capacity to own infrastructure running third-party AI code. No
  central observability means no feedback loop. The product becomes a deployment-consulting
  business rather than a software business.
- **Option B rejected** (shared multi-tenant): attorney-client privilege is strained by two
  firms' documents sharing a database, even with logical isolation. Firms routinely represent
  clients adverse to each other, and "your competitor's data is one table-join away" is unsellable.

Full elaboration in `SECURITY.md`. **Deferred under D-003. Nothing is provisioned.**

**D-004: ANTHROPIC API DIRECTLY, NOT AWS BEDROCK (LOCAL DEMO STAGE)**

**Date:** 2026-04-24
Direct API is simpler, cheaper to start, and has no infrastructure prerequisite. Revisit when
real client documents enter the system, where Bedrock's data-residency and IAM-native access
story may matter more. See **O-002**.

---

**CONTRACT REVIEW ARCHITECTURE**

**D-005: XGBOOST DECIDES, CLAUDE DESCRIBES, VERIFICATION PROVES**

**Date:** 2026-09-08 · Implements `ARCHITECTURE.md` §7 · Resolves O-001

An LLM reading a contract is not a machine-learning product. The Sprint 1 design has no learned
model, no retrieval, and no domain grounding, which produces three failures a law-firm evaluator
will find:

- **No calibration.** "High risk" means whatever Claude felt it meant on that document. No score,
  no threshold, no consistency between two runs on the same contract.
- **No decomposable explanation.** The tool asserts. It cannot break a judgment into contributing
  factors, and attorneys are trained to interrogate reasoning. Prose is not interrogable.
- **Nothing improves.** Every run starts from zero. No artifact gets better as contracts pass
  through it, so there is no moat and no defensible technical story.

The fix is not to replace the LLM but to **demote** it, from being the entire product to being
the explanation layer over a model that produces a number.

**The binding constraint: steps 6 and 8 must never merge.** The moment Claude is permitted to
adjust the score, the system reverts to an LLM wrapper with extra steps and loses calibration,
reproducibility, and the audit trail.

**Keep, do not rewrite.** The FastAPI/Pydantic backend, the extractor, and `verify_dates()` all
survive intact. The new work sits beneath them.

**D-011: PGVECTOR OVER CHROMA**

**Date:** 2026-09-08
Chroma is easier to start. pgvector means one system provides persistence, relational queries,
and vector search, and Postgres/SQL is on the owner's skills list while Chroma is not. One dependency,
two needs met, one transferable skill.

**D-012: XGBOOST OVER A NEURAL MODEL**

**Date:** 2026-09-08
Tabular features over a small corpus is exactly where gradient boosting wins. SHAP gives
per-feature attribution an attorney can argue with. A fine-tuned transformer would need far more
data than CUAD provides and would produce a judgment nobody can decompose, which forfeits the
one property that makes this defensible in a legal setting.

**D-013: TWO RETRIEVAL INDEXES, NEITHER OF WHICH IS THE TRAINING SET**

**Date:** 2026-09-08 · Implements `ARCHITECTURE.md` §8

Retrieval and training were being conflated. They are separate problems with separate corpora:

- **Index A, market baseline:** answers "how does the market write this clause?" Built from CUAD
  clause spans. Requires no labels, so it is available today at zero acquisition cost. Makes
  statements like *"this liability cap is more aggressive than most in a 510-contract reference
  set"* possible with no client.
- **Index B, firm playbook:** answers "how does this compare to what *your firm* requires?"
  Hand-authored today (~45 clauses: 12–15 types × preferred/fallback/unacceptable). This is not a
  demo shortcut. It is what the commercial tools are. Kira, Luminance and LegalOn are all
  playbook-driven. When a client lands, their playbook replaces the synthetic one, and that swap
  *is* the onboarding process being sold.

**Corollary:** retrieval does not evaluate the model. Evaluation is a held-out labeled test split.
Retrieval grounds the explanation. Conflating the two would produce a system that looks evaluated
and is not.

**D-006: CORPUS SPLIT HYGIENE, WITH ONE SPLIT ENFORCED ONCE FOR BOTH TRAINING AND INDEXING**

**Date:** 2026-09-08 · Binding on `ARCHITECTURE.md` §8 and `DATA.md`

**The rule:** CUAD is split by **contract**, never by clause. The retrieval index is built
**only** from the training split. Contracts in the validation or test splits are never embedded,
never indexed, and never retrievable.

**Why it matters more than it looks.** If a test contract's own clauses sit in the retrieval
index, retrieval returns a near-identical clause and the explanation reads as excellent. Every
offline metric improves. The contamination is invisible in evaluation and would survive right up
until a partner ran the tool on a contract that had never been seen, at which point quality
would collapse with no warning and no diagnosis.

**Splitting by clause instead of by contract has the same effect through a different door:**
clauses from one contract share drafting style, defined terms, and party names, so a clause-level
split leaks the same document across train and test.

**Enforcement:** one split function, one random seed, one manifest of contract IDs per split,
written to disk and version-controlled. Both the training pipeline and the index builder read
that manifest. Neither computes its own split. A test that asserts zero intersection between the
index manifest and the test manifest is worth writing before either component exists.

**D-015: COVERAGE GATE, SO THE EVIDENCE COUNT TRAVELS WITH EVERY COMPARISON**

**Date:** 2026-10-01 · Implements `ARCHITECTURE.md` §8.2

Similarity search always returns neighbours, however thin the evidence behind them. A clause
type backed by nine contracts produces matches that look as confident as one backed by two
hundred: the escrow probe scored *higher* similarity than the liability-cap probe. Similarity
measures how close the matches are, while coverage measures how many there are. A better embedding
model improves the first and cannot touch the second.

- **n counts contracts, not clauses.** Clauses from one contract share a drafter, defined terms
  and house style, so they are one market data point, not many. Source Code Escrow has 49 clauses
  from 9 contracts.
- **Thresholds: market ≥ 100 contracts, limited 30 to 99, insufficient < 30.** 30 is the
  conventional floor below which a sample says little about a population, and 100 is roughly a
  third of the 335 indexed contracts, so "most of the market" means something. Both are
  judgment calls, not derived. Revisit when Index A grows with EDGAR.
- **Language is fixed per tier, in code.** Only `market` may frame a clause comparatively.
  Thin tiers still return neighbours, because examples are useful. The *claim* is what is withheld.
- **Rejected: a single minimum below which nothing is returned.** It hides useful examples and
  gives the attorney no signal about why.

**What it locks in:** step 8's verification must eventually check Claude's prose against the
tier. The gate today constrains the framing sentence, not free text Claude writes around it.

**D-016: CLAUSE CLASSIFIER IS MULTI-LABEL, WITH BALANCED CLASS WEIGHTS, AND TF-IDF LEADS FOR NOW**

**Date:** 2026-10-01 · Implements `ARCHITECTURE.md` §7.3

- **Multi-label, not single-label.** 619 of 6,088 unique training texts carry more than one
  CUAD type (e.g. a cap with a fraud carve-out is both *Cap On Liability* and *Uncapped
  Liability*). Single-label would score correct answers as wrong on ~10% of clauses.
- **`class_weight="balanced"`.** Without it, each one-vs-rest classifier learned that "no" is
  right 99%+ of the time, and 9 of 37 types never cleared the 0.5 threshold and scored F1 = 0.
  Diagnosed by the owner. Macro-F1 rose 0.27 → 0.67 (TF-IDF) and 0.36 → 0.50 (embeddings).
- **TF-IDF currently beats embeddings (0.672 vs 0.504).** Unexpected. Likely cause: many CUAD
  types are defined by exact legal phrases ("most favored", "escrow"), which TF-IDF scores
  directly and a general-purpose embedding model blurs. The embedding model has not earned
  its complexity for this task yet.
- **Rejected for now:** per-type threshold tuning, a legal-domain embedding model, combining
  both feature sets. Each is a plausible next lift, but none is justified before the baseline is
  understood.

**Open:** which model feeds step 5. Not decided until the test split is used once, at the end.

**D-019: THE DEPLOYED CLASSIFIER TRAINS ON SEGMENTS, NOT ATTORNEY SPANS**

**Date:** 2026-10-15 · Implements `ARCHITECTURE.md` §7.5 · Answers D-016's open question for the demo
- **Train on what production sees.** The 05 model learned only from attorney-cut clauses, all of
  which have a type. Real contracts are ~80% definitions, recitals and boilerplate. On real
  segments it labelled a wrong type twice as often as a right one (precision 0.32). Adding the
  21,293 typeless segments as negatives raised precision to 0.47 at the same recall.
- **Threshold 0.7, not 0.5.** For an attorney, a wrong label costs trust faster than a missed
  one costs time, since they read the contract either way. 0.7 had the best macro-F1 and lifts
  precision to 0.62. It was chosen on validation, so the validation score is mildly optimistic.
  The one-time test-split evaluation is the honest figure.
- **Show weakness, don't hide it.** Types under 0.5 F1 are displayed with a warning and never
  drive a market comparison, rather than being silently dropped. An attorney who learns the
  system admits uncertainty trusts its confident labels more.
- **TF-IDF over embeddings** for the demo, per D-016's validation results. Not re-tested on segments.
- **Rejected for now:** per-type thresholds (overfits 76 validation contracts), embedding model
  on segments (slower to serve, lost on spans).

**D-020: THE PLAYBOOK IS SHOWN BESIDE THE CLAUSE, NOT USED TO JUDGE IT**

**Date:** 2026-10-15 · Implements `ARCHITECTURE.md` §8.3
The plan (D-013) was to embed the playbook and tell the attorney which position a clause is
closest to. Measured on the JHU license, the similarity gap between preferred, fallback and
unacceptable was usually 0.01 to 0.1, and a warranty disclaimer came out "closest to
unacceptable". Embeddings measure *topic*. The three positions share a topic and differ in
*stance* (who may do what, at what cost). Stating a position from similarity would put a
false legal characterization in front of a partner. **So:** Index B is a lookup by clause type,
shown beside the clause for the attorney to compare. Judging stance is the rules' job (D-021).
At 45 entries a database adds a build step and no speed, so it lives in a tracked JSON file.
**Revisit when:** a client playbook grows past a few hundred entries, or a stance-aware method
(rules, or Claude with verification) is measured to beat the rules.

**D-021: RULE-BASED RISK BASELINE BEFORE ANY LEARNED RISK MODEL**

**Date:** 2026-10-15 · Implements `ARCHITECTURE.md` §7.6 · `DATA.md` item 7
- **Why rules first:** O-005 blocks a learned risk model, and a partner can read and dispute
  every rule. They are also the bar XGBoost must beat later.
- **The playbook is the rules' test set.** Every unacceptable entry must fire, and no preferred
  entry may. This keeps rules and playbook in agreement as either changes.
- **Protections are searched contract-wide** for three rules. Building them per-clause produced
  a false positive (termination clause flagged although a separate survival clause protected
  accrued royalties), as well as a human misreading of the audit clause on the same contract.
- **Absence is never stated as fact.** Missing-clause findings say "not detected" and that
  detection can miss, because the classifier's recall is ~0.64.
- **Accepted gaps:** no party-role detection (L-15) and no measured accuracy (L-16). Both are
  disclosed, not hidden.

**D-022: CLAUDE OPUS 5.5, US INFERENCE, PARALLEL CALLS, SERVER-SIDE FALLBACK**

**Date:** 2026-10-15 · Closes L-11 · Touches O-002, O-004
- **Model `claude-opus-5-5`.** Measured on the JHU license: Opus 5.5 and Sonnet 5.5 both took
  ~55s and found the same substantive defects (undefined "NET REVENUES", wrong survival
  cross-references). Sonnet 4.6 took ~38s and missed them. Speed is set by the length of the
  risk list, not the model, so the current default model was kept. Cheaper Sonnet 5.5 is a
  one-line `.env` change if cost matters at volume.
- **`inference_geo = "us"`.** The default was "global", so a client's contract could be processed
  outside the US. For privileged legal documents US-only processing is the defensible default.
  It is a step toward, not proof of, the data-residency story in O-002 / O-004. Configurable.
- **Parallel calls over prompt caching.** The three calls used to run in sequence so calls 2 and 3
  hit the cache (~1.2× input cost, 72s). In parallel they mostly miss it (~3× input cost, a few
  cents per contract) and finish in the time of the slowest. Waiting costs more in a demo.
- **Server-side fallback on.** If a safety classifier declines a contract, the API retries on
  a fallback model rather than failing the demo. A final refusal is surfaced as an error.
- **Claude reviews from the licensor's side** (D-018), and every quote it returns (dates and
  risks) is verified against the source or dropped (closes L-01).
- **SDK not upgraded.** 0.42 works with these fields via `extra_body`. The 1.x upgrade (L-10)
  is a deliberate task, not a demo blocker.

**D-023: EVERY CLAUSE IS SHOWN WITH WHAT WAS CHECKED, AND AI RISKS SIT ON THE CLAUSE THEY QUOTE**

**Date:** 2026-10-29 · Implements `ARCHITECTURE.md` §7.7 · Owner's call after the first hands-on run
- **The problem the owner raised:** Clause Review showed only clauses the classifier could type, and
  the AI risks were a separate list. An attorney could not tell "checked, nothing found" from
  "never looked at," so every unmentioned clause had to be read as if the tool did not exist.
  The attorney signs off on the whole contract, and silence is not a usable answer.
- **Four statuses, not three.** The owner approved flagged / checked / not recognized. Building it
  showed a fourth case: a clause typed as, say, Post-Termination Services has no rule written
  for it. Calling it "checked" would claim work that never ran, so it is `no_checks`.
- **No status means safe.** "Checked · no findings" means our 23 rules did not fire. Their
  accuracy is unmeasured (L-16), so "low risk" or "OK" would be an unsupported legal
  assurance. The wording and tooltips say so on screen.
- **AI risks are placed by their verified quote, not by asking Claude.** Every risk already
  carries a quote checked against the document (D-008), and its position tells us its clause, at no
  extra API cost. Claude's own `clause_index`, if it sends one, is discarded. A quote found twice
  or crossing a clause boundary stays in the general list rather than be guessed.
- **Rejected: a Claude call per clause** to write a one-line read on every clause. It would add
  cost and time to a ~60s request and many more AI sentences to verify.
- **What this exposed:** on the real JHU license, 35 of 59 clauses get no rule checks
  (25 after AI risks are placed). Showing that is the point. It is also the clearest
  measure of how much the classifier and rules still have to cover.
- **Locks in:** the UI lists clauses in document order (flagged-only is a filter, not the
  default). `AnalysisResult.risks` still holds every verified risk, so totals stay countable.

**D-024: PUBLIC RELEASE LABELS AWS AS "TARGET", AND THE REFERENCE BUILD RUNS LOCALLY**

**Date:** 2026-12-08 · Owner's call · Upholds D-003
- **Chosen:** the public repo presents Byzlex as a reference architecture for the customer's own
  AWS account, with the AWS design (`SECURITY.md`) labelled *target, not yet provisioned*, and the
  local Docker build labelled as what runs today.
- **Rejected for now: a minimal Terraform deploy before going public.** It would reverse D-003 and
  delay release by several sessions. It is the next milestone after release, not a precondition.
- **Why it matters:** a buyer who finds an un-deployable "deploys into your account" claim stops
  trusting the eval numbers too. Same discipline as O-004: say what is built, label what is target.

**D-025: PUBLIC CODE IS "ALL RIGHTS RESERVED", WITH NO OPEN-SOURCE LICENSE**

**Date:** 2026-12-08 · Owner's call
- The repo is public to be read and evaluated, not reused. A `LICENSE` file states all rights
  reserved so the absence of a license is not mistaken for an oversight.
- CUAD-derived material (sample contract, split manifest, eval results) stays under CC BY 4.0 with
  attribution to The Atticus Project. Our copyright cannot extend over it.
- **Rejected: Apache-2.0 / MIT.** They maximize adoption, which is not the goal, and they would let a
  competitor ship the playbook and rules as-is.
- **Locks in:** no outside contributions are accepted without a separate agreement.

**D-026: HASH-CHAINED AUDIT LOG IN POSTGRES, WITH ATTORNEY SIGN-OFF GATING THE RECORD**

**Date:** 2026-12-08 · Implements `ARCHITECTURE.md` §7.8 · Partially closes L-13
- **Two layers, not one.** A trigger refusing UPDATE/DELETE/TRUNCATE stops app bugs, but the
  table owner can switch it off. A SHA-256 chain (each row hashes the one before) catches that.
  The tests prove both, including an edit made with the trigger disabled.
- **What it does not catch:** deleting the newest rows, or dropping the table. Mitigation today
  is recording `head_hash` off-box (RUNBOOK). The real fix is the target design (S3 Object Lock /
  separate audit KMS key in the customer's account, per `SECURITY.md`), deferred under D-024.
- **Fingerprint, not filename.** `analysis.created` stores the document's SHA-256, size, model and
  playbook version, never its name or text: a filename like "Acme_v_Smith_settlement.pdf" is itself
  privileged. Attorney notes and edited wording *are* stored, because that is the work product the log exists to keep.
- **Fail closed.** If the audit write fails, the analysis is withheld (503) even though Claude was
  already paid for. An unaccountable result in a legal tool costs more than one wasted call.
- **Sign-off is a gate.** Refused until every finding has a decision. After it, decisions are closed.
  Re-deciding before sign-off appends a new row: history is kept, latest wins.
- **Reviewer names are self-asserted** and logged as `(unauthenticated)` until login exists (L-13).
- **Rejected:** a separate audit database or DynamoDB now (adds a service for no new guarantee
  locally), and HMAC-signed rows as in `SECURITY.md` (needs key management, which belongs with KMS in AWS).
- **Locks in:** finding ids (`ai-N`, `rule-cN-RXX-N`, `missing-M-XX-N`) are positional within one
  analysis. They are stable for that analysis, not across re-runs of the same document.

**D-027: MONITORING WITH PROMETHEUS METRICS + JSON LOGS, NEVER DOCUMENT CONTENT**

**Date:** 2026-12-08 · Implements `ARCHITECTURE.md` §7.9
- **Prometheus format** because every monitoring stack reads it (Grafana, Datadog, CloudWatch agent,
  Amazon Managed Prometheus). It keeps the AWS target open without building for it now (D-024).
- **Rejected: CloudWatch Embedded Metric Format today.** It only becomes metrics inside AWS.
  Locally it is just log lines nobody graphs. Revisit with the Terraform milestone.
- **Rejected: running Prometheus + Grafana in docker-compose.** Two more services to keep alive
  for a one-person local build. `/metrics` is scrapeable the day someone points a collector at it.
- **What is measured is chosen for an operator of a legal AI system**, not generic web health:
  verification drop rate (how often Claude quotes text that is not in the contract, which is the
  hallucination signal), Claude tokens (spend), audit-write failures (the fail-closed path),
  clause-status mix and classifier top-probability (the inputs to the drift check).
- **Nothing identifying in telemetry.** No filenames, text, or exception messages (they can quote
  the document) in logs. Route labels are path patterns, so analysis ids never become series.
- **Known gap:** metrics are in-process and reset on restart, and there is no alerting yet. Thresholds
  live in `RUNBOOK.md`. `/metrics` and `/ready` are unauthenticated. That is fine on localhost, but they must sit
  behind the private network in AWS.

**D-028: SIDE-BY-SIDE DOCUMENT VIEW, RENDERED IN THE BROWSER, LOCATED BY TEXT SEARCH**

**Date:** 2026-12-08 · Owner's call · Implements `ARCHITECTURE.md` §7.10
- **Why:** the reviewer can check every clause, rule quote and AI quote against the real document
  instead of our extraction of it. The owner wanted it optional: a toggle, not a fixed layout.
- **Rendered from the file already in the browser.** Nothing is re-uploaded or stored server-side,
  so the privilege posture of D-026 is unchanged.
- **Vendored, not CDN.** A page that handles privileged documents should run no code fetched from a
  third party at run time. (Tailwind and Google Fonts were still CDN-loaded until D-029 removed
  them.) PDF.js runs with `isEvalSupported: false`.
- **The page is now served by FastAPI** (`/app/`, `/` redirects). PDF.js ships only as ES modules,
  which browsers will not load from `file://`. This reverses the "open the file directly" demo step.
- **Locating is a search, not a mapping.** Server offsets (pypdf text) cannot address PDF.js text.
  Both sides are reduced to letters and digits. A long clause with no exact match may be located by
  its first and last 60 characters, and says so. A miss is shown as a miss, with no guessed highlight
  (same rule as D-023). A finding's quote is searched inside its own clause first.
- **Rejected:** server-side coordinates via PyMuPDF (AGPL, incompatible with D-025) or pdfplumber
  (would change the extractor the segmenter and classifier were evaluated on), and converting DOCX with
  LibreOffice (~500 MB dependency, and the server would write the document to disk). The owner chose
  docx-preview (option A).
- **Highlights are overlay boxes**, not edits to the rendered text, so the search index never goes stale.
- **Measured, not assumed:** on 10 real CUAD validation PDFs, 646 of 652 clauses located exactly. The
  2 misses were page numbers the segmenter emitted as clauses (a segmenter issue, not a viewer one).
- **DOCX links are stripped** after render: a crafted document can carry `javascript:` links, and the
  page runs on the same origin as the API.

**D-029: CONTRACT REVIEW REDESIGN WITH MOCKUP STRUCTURE, BYZANTIUM BRAND, AND NO CDN**

**Date:** 2026-12-08 · Owner's call · Implements `ARCHITECTURE.md` §7.11 · Supersedes the Tailwind half of D-010
- **Why:** The owner found the first UI plain and wanted the structure of an earlier concept mockup
  (findings rail, stat tiles, clause list, finding detail) without its crowding, styled for serious
  legal work and the Byzantium brand.
- **Light ivory theme, not the mockup's dark one** (owner's call). Attorneys read for hours and print,
  and the brand site is light. Royal purple header with a gold rule. Rubik headings, DM Sans text, and
  Source Serif 4 for contract text so the document reads like a document.
- **The document view is a tab in the right panel** (owner's call), not a slide-over. A compact
  decision bar sits above the document so a finding can be decided without leaving it.
- **Decisions moved from inline buttons on every finding to one detail panel**, reached from the
  rail. The owner's first click-through stalled at 23 of 24 because one finding sat out of sight at the
  bottom of the page. The rail lists every finding with its decision state, and "Next undecided"
  walks the ones left.
- **Clean clauses collapse into one line**, so flagged clauses stand out. The line still counts the
  "not recognized" clauses, because those need a human read (D-023 wording kept: never "safe").
- **Tailwind CDN and Google Fonts removed.** Closes the gap D-028 flagged: the page now fetches no
  code or fonts from a third party (verified: zero off-origin requests in a full review). Fonts are
  OFL-licensed, copied into `frontend/vendor/fonts/` with their licences. Still no build step (D-010).
- **Rejected:** keeping Tailwind via its CLI (adds npm and a build step for one page) and the mockup's
  gold-on-black palette (that mockup was styled for a client's brand, not Byzantium's).

**D-030: QUALITY CHECK AGAINST THE PUBLISHED NUMBERS, DRIFT MEASURED ON MODEL CONFIDENCE**

**Date:** 2026-12-08 · Owner's call · Implements `ARCHITECTURE.md` §7.12
- **Why:** the README publishes precision and recall measured on CUAD. Those numbers only hold for a model that still scores them and for uploads that still resemble CUAD. The owner asked for a check on each before going public.
- **The quality check compares against the published file, not a fresh guess.** A retrained model that scores more than 0.02 below the numbers in `segment_classifier_v1.json` fails, and so does any type that loses its "reliable" status, because that status decides what the app shows. The check reuses the training script's labelling so it scores exactly what training scored.
- **Drift is measured on the model's own confidence, not on contract text.** Each analysis records how many of its clauses fell in each of ten confidence bands. Counts reveal nothing about the document, so they can sit in the audit log, which means the record survives restarts and cannot be quietly edited. Storing embeddings or text for a richer drift measure was rejected: it would put document content into a log that is meant never to hold any.
- **PSI with the conventional cut-offs** (under 0.10 stable, 0.10 to 0.25 watch, above 0.25 drift). It is widely understood, which matters when explaining the result to a firm.
- **No verdict below 300 clauses.** A single real contract from the CUAD validation set scores PSI 0.78 on its own, so small samples would raise false alarms.
- **What drift does not mean:** that the review is wrong. It means uploads look unlike the contracts the published numbers came from, so the clause types deserve less trust until the model is checked on that kind of contract. Firm documents are expected to drift from SEC filings. That is the signal to build the attorney-labelled set in `DATA.md`.
- **Not done yet:** drift on the AI review itself (rate of dropped quotes is watched in `RUNBOOK.md` but has no baseline), and automatic alerting.

**D-014: THE SPRINT 1 LIMITATIONS ARE ACCEPTED, NOT OVERLOOKED**

**Date:** 2026-09-08 · Catalogued in `ARCHITECTURE.md` §6

They are written down so we choose when to pay them rather than discovering them in front of a
partner. Notes on the ones that are not purely cosmetic:

- **L-01 (risks unverified while dates are)** is an inconsistency in the hallucination story and
  the fix is small. It is the first thing to close if a demo is imminent.
- **L-02 (substring matching)** means we currently cannot distinguish a false drop from a caught
  hallucination. That ambiguity is itself a reporting problem, not only an accuracy one.
- **L-04 (no OCR)** kills the demo on any scanned filing. Real, but not on the critical path to a
  working model.
- **L-10/L-11 (stale SDK and model pins)** are scheduled upgrades, not free ones. Pinned is stable,
  and moving is a deliberate task.

---

**IMPLEMENTATION DECISIONS**

**D-007: PROMPT CACHING ON THE DOCUMENT BLOCK**

**Date:** 2026-04-24
The document text is the expensive part of the prompt and is identical across all three calls.
Marking it `cache_control: ephemeral` means calls 2 and 3 read it from cache (~0.1× input cost)
instead of paying full price. Three analyses for roughly the price of one.
**Caveat:** the cache only engages above ~1024 tokens, so short documents pay full freight three
times. Verify with `usage.cache_read_input_tokens` before quoting per-document costs to a client.

**D-008: DATE VERIFICATION IS A MECHANISM, NOT A PROMPT INSTRUCTION**

**Date:** 2026-05-01
An LLM that invents a filing deadline does not merely produce a wrong answer. It ends the sales
conversation, and in production it creates malpractice exposure. Claude is therefore required to
return the verbatim source phrase for every date, and that phrase is checked against the document.
No match, no display. This is what makes "we don't hallucinate dates" a claim about the system
rather than a claim about the prompt.

**D-009: `DateExtraction.date` IS A STRING, NOT A `datetime`**

**Date:** 2026-05-01
Legal dates are frequently partial or relative: "Q4 2024", "within 30 days of service". Forcing
them into a date type would either crash or silently invent precision that the source document
does not contain. Inventing precision is the specific failure mode this product exists to prevent.

**D-010: NO FRONTEND BUILD STEP IN SPRINT 1**

**Date:** 2026-04-24
*Tailwind-via-CDN superseded by D-029 (hand-written CSS). "No build step" still holds.*
Tailwind via CDN, no `package.json`, no npm. A build pipeline buys nothing before there is a
second page. Revisit when the UI needs shared components, likely alongside the React/TypeScript
work on the skills list.

---

---

**OPEN DECISIONS**

Unresolved. Until each is answered, **neither version is stated as fact to a prospect.**

| ID | Decision | Status | Needed by |
|---|---|---|---|
| O-001 | Contract Review technical architecture | **Closed 2026-09-08** → D-005 | n/a |
| O-002 | Claude access path: Anthropic API vs. Bedrock | Deferred | First client deployment |
| O-003 | Tenant isolation: per-account vs. single-table DynamoDB | Deferred | Before any Terraform work |
| O-004 | Compliance claims | **Open, highest exposure** | Immediately, for anything said to a prospect |
| O-005 | Risk-labeling scheme for CUAD | **Open, gates the model** | Before step 6 is real |

Each open item below appears in `BYZLEX TECHNICAL STACK.md` (business-development material) in a
form that conflicts with what is recorded in this repo. The repo's version governs engineering.

**O-002: CLAUDE ACCESS PATH**

Code calls the Anthropic API directly (D-004). BD material lists AWS Bedrock. These differ in
billing, available features, region and data-residency guarantees, and model availability. Direct
API is correct for the local demo either way. The decision matters at first client deployment.

**O-003: TENANT ISOLATION**

`SECURITY.md` specifies a per-client **AWS member account** with RDS Postgres, and explicitly
rejects shared multi-tenancy. BD material specifies **single-table DynamoDB + GSI** isolation,
described as scaling "without provisioning overhead." These are not variations on a theme. They
are opposite answers. Single-table-with-partition-key *is* the shared multi-tenant model that
D-002 rules out on privilege grounds. Per-account isolation is the more defensible story for a law
firm and the more expensive one to operate. This determines the entire Terraform module structure
and needs one answer before that work begins.

**O-004: COMPLIANCE CLAIMS (HIGHEST EXPOSURE)**

BD material states HIPAA / GLBA / Colorado AI Act **compliant**, plus immutable CloudWatch audit
logging and drift detection. In this repo: no cloud, no audit log, no encryption at rest, no
access control. `SECURITY.md` correctly frames all of it as a hardening-sprint target.

The SOC 2 line in the BD material is the right template: "achievable in a 6-month window, *not
yet attested*, disclose honestly when asked." Applying that discipline to the rest closes the gap.

**Language that is currently defensible:** not "compliant," but *"architected against HIPAA, GLBA,
and the Colorado AI Act from day one, with the controls documented in our security architecture."*
True, checkable, and still differentiating: in-state Colorado AI Act fluency is a real edge.

**O-005: RISK-LABELING SCHEME**

CUAD labels clause **presence and location**, not clause **risk**. It answers "where is the
indemnification clause," not "is this indemnification clause bad for my client." Pipeline steps
2–5 can train on CUAD as-is, but step 6 cannot until a risk-labeling scheme exists and is applied.
Options and their costs are worked in `DATA.md`. This is the single hardest dependency in the
Contract Review build, and it is a data problem rather than an engineering one.
