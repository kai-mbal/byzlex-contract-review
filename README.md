# Byzlex Contract Review

Byzlex Contract Review reads a commercial contract and returns a clause-by-clause review that an attorney checks, decides on and signs off. Every clause is typed by a model trained on attorney-annotated contracts, checked against a firm playbook with fixed rules, and compared with market practice. A large language model adds a plain-English review, and every passage it quotes is verified word for word against the document before it reaches the screen.

This repository is a reference build from Byzantium, a cloud and AI consultancy for law firms. It is published to show how the system is built and how well it performs, measured on a public dataset.

**STATUS**

| Part | State |
|---|---|
| Contract Review, IP license agreements (licensor side) | Reference build. Runs locally today with Docker. |
| Deployment into a dedicated AWS account per client firm | Target design, documented in `docs/SECURITY.md`. Not provisioned. |
| Case Intelligence, Legal Research | Planned. Not in this repository. |

**NO CLIENT DATA**

No client document has ever been processed by this build, and none is included here. Everything in this repository was built and evaluated on public or synthetic material:

- **CUAD**, 510 commercial contracts filed publicly with the SEC and annotated by attorneys (see Attribution below). The dataset is not redistributed here. It is downloaded separately.
- **Synthetic samples** written for testing, with fictional parties, marked SYNTHETIC in the file name and text.
- **One public contract** from CUAD's validation split, used as a Word sample.

Uploaded files are deleted from the server when each request finishes. The audit log identifies a document only by its SHA-256 fingerprint, never by its name or text.

**WHAT HAPPENS TO A CONTRACT**

1. Text is extracted from the PDF or Word file.
2. The text is split into clauses, and each clause is typed against 37 CUAD categories by a multi-label classifier.
3. Clause types that the model gets right reliably (validation F1 of 0.5 or above) are compared with similar clauses from the CUAD training contracts. Each comparison states how many contracts stand behind it.
4. Fixed, readable rules check each clause against the firm playbook, and flag expected clauses that are missing.
5. Claude writes a summary, critical dates and risks. Any date or risk whose quote is not found in the document is dropped, and the number dropped is shown.
6. An attorney accepts, rejects or edits every finding, then signs off. Each decision is written to a hash-chained audit log.

**ARCHITECTURE**

```mermaid
flowchart LR
  subgraph today["Runs today: local reference build"]
    UI["Browser<br/>review workspace and document view"] -->|upload| API["FastAPI service"]
    API --> EX["Text extraction"]
    EX --> SEG["Clause segmenter"]
    SEG --> CLF["Clause classifier<br/>TF-IDF + logistic regression"]
    CLF --> MKT["Market comparison<br/>pgvector, CUAD train split"]
    CLF --> RULES["Playbook rules"]
    EX --> LLM["Claude API<br/>summary, dates, risks"]
    LLM --> VER["Quote verification<br/>unverified items dropped"]
    MKT --> RES["Review result"]
    RULES --> RES
    VER --> RES
    RES --> UI
    UI -->|decisions and sign-off| AUD[("Audit log<br/>hash-chained, append-only")]
    MKT --- PG[("Postgres + pgvector<br/>Docker")]
    AUD --- PG
    API -.-> MON["/metrics, /ready, /drift, JSON logs"]
  end
  subgraph target["Target: not provisioned"]
    AWS["Dedicated AWS account per firm<br/>private VPC, RDS, S3, KMS keys per data class,<br/>Cognito with MFA, CloudWatch, CloudTrail"]
  end
  today -.->|same services, deployed per firm| target
```

Full detail, including every pinned version, is in `docs/ARCHITECTURE.md`. The reasoning behind each choice, with what was rejected, is in `docs/DECISIONS.md`.

**EVALUATION ON CUAD**

The 510 CUAD contracts were split once, by contract, into training (357), validation (76) and test (77) sets. The split is recorded with checksums in `data/splits/manifest_v1.json`, and the market comparison index is built from training contracts only. The test set has not been used. All numbers below are on the validation set and come from the result files in `data/results/`.

*Clause typing, on the clauses as the segmenter produces them (5,517 validation segments)*

| Decision threshold | Precision | Recall | Macro F1 |
|---|---|---|---|
| 0.5 | 0.470 | 0.757 | 0.505 |
| 0.6 | 0.541 | 0.701 | 0.518 |
| **0.7 (deployed)** | **0.618** | **0.644** | **0.520** |

The threshold favours precision: an attorney loses more trust from a wrong label than from a missing one. 24 of the 37 clause types reach F1 0.5 or above and are treated as reliable. The rest are still shown, marked low reliability, and get no market comparison.

| Strongest types | F1 | Weakest types | F1 |
|---|---|---|---|
| Governing Law | 0.94 | Competitive Restriction Exception | 0.16 |
| No-Solicit of Employees | 0.84 | Non-Disparagement | 0.13 |
| Expiration Date | 0.78 | Volume Restriction | 0.11 |
| Anti-Assignment | 0.78 | Most Favored Nation | 0.00 |
| Cap on Liability | 0.76 | Price Restrictions | 0.00 |
| License Grant | 0.75 | Unlimited/All-You-Can-Eat License | 0.00 |

*Model choice, on the attorney-marked clause spans (1,348 validation spans)*

| Model | Macro F1 |
|---|---|
| Majority class baseline | 0.005 |
| Sentence embeddings + logistic regression | 0.504 |
| **TF-IDF + logistic regression (deployed)** | **0.672** |

*Clause segmentation (1,545 attorney spans in 74 validation contracts)*

| Method | Attorney spans fully inside one segment |
|---|---|
| Fixed 80-word windows (baseline, same median size) | 39.0% |
| **Byzlex segmenter** | **95.7%** |

*Document view, finding each clause in the rendered PDF (10 CUAD validation filings)*

646 of 652 clauses were located exactly, 6 appear in several places and are all highlighted, and 2 were not found (both were bare page numbers).

*Example.* On the synthetic patent license in `samples/ip_license/`, with no language model involved, the clause pipeline finds 17 clauses and the rules raise 16 findings plus one missing-clause check. Rule `R09` flags clause 2.2 ("The license granted in Section 2.1 is perpetual and irrevocable and shall survive any termination of this Agreement, including termination for Licensee's breach or non-payment") and cites the playbook's walk-away position for that clause type. Every one of the 17 clauses and 16 rule quotes is located exactly in the rendered PDF. The synthetic contract was written knowing the rules, so it shows behaviour, not accuracy.

*Keeping the numbers honest.* `backend/scripts/08_quality_check.py` re-scores the deployed model against the numbers above and fails if any falls more than 0.02, or if a reliable type loses that status. Its last run reproduced them exactly. `GET /drift` compares how confident the model is on recent uploads with how confident it was on CUAD validation contracts (population stability index, no verdict under 300 clauses). Only counts are recorded for this, never document text.

*Not yet measured.* Rule and AI findings have not been scored against attorney judgement. That needs an attorney-labelled set and is the next evaluation milestone (`docs/DATA.md`). Risk severity is shown as the rules and the model state it, not as a validated score.

**HUMAN REVIEW AND AUDIT LOG**

- Every finding (rule, missing clause, or AI risk) is a draft until an attorney accepts, rejects or edits it.
- Sign-off is refused by the server until every finding has a decision. After sign-off, decisions are closed.
- Each analysis, decision and sign-off is appended to an audit table in which every row carries the SHA-256 hash of the previous row. Database triggers refuse updates, deletes and truncation.
- `GET /audit/verify` recomputes the whole chain and reports the first broken link, if any.
- If the audit write fails, the result is withheld rather than shown without a record.
- Reviewer names are typed, not authenticated, and are recorded as unauthenticated until login exists.

**RUNNING LOCALLY**

Requirements: Python 3.13, Docker, an Anthropic API key, and the CUAD v1 annotation file (`CUADv1.json`, see `docs/DATA.md`).

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # add your Anthropic API key and a local database password

docker compose up -d                                     # Postgres + pgvector
# the train/validation/test split is already recorded in data/splits/
python backend/scripts/03_extract_clauses.py
python backend/scripts/04_build_index_a.py               # market index, about 1 minute
python backend/scripts/07_train_segment_classifier.py    # clause model, about 20 seconds
python -m pytest backend/tests -q

uvicorn backend.app.main:app
open http://localhost:8000/                              # try a file from samples/ip_license/
```

Operating the service (health checks, metrics, the quality and drift checks, and what to do when something fails) is covered in `RUNBOOK.md`.

**DOCUMENTATION**

| File | Contents |
|---|---|
| `docs/ARCHITECTURE.md` | What is built: structure, versions, data shapes, pipeline, limits |
| `docs/DECISIONS.md` | Why it is built that way, and what was rejected |
| `docs/DATA.md` | Datasets, licences, the split and evaluation targets |
| `docs/SECURITY.md` | Target security and compliance design for client deployment |
| `docs/KNOWN_BUGS.md` | Open defects |
| `RUNBOOK.md` | Running, monitoring and recovering the service |
| `NOTICE.md` | Dataset and third-party attribution |

**ATTRIBUTION**

This project uses the Contract Understanding Atticus Dataset (CUAD) v1 by The Atticus Project, licensed under CC BY 4.0. Details, including what was derived from it, are in `NOTICE.md`.

**LICENSE**

Copyright 2026 Byzantium. All rights reserved. This repository is published for review only. See `LICENSE`. Third-party components keep their own licences, listed in `NOTICE.md`.
