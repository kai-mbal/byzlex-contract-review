# Byzlex: Data Strategy (Contract Review)

**What this document is:** the corpora. What data the system needs, what each corpus can and
cannot supply, how it is acquired, and how it is split.

**What this document is not:** the pipeline that consumes it (`ARCHITECTURE.md` §7–8) or the
reasoning behind the design (`DECISIONS.md` D-005, D-006, D-013).

---

**0. THE CENTRAL DISTINCTION**

Corpus acquisition is **two problems, not one.** Conflating them is the most expensive mistake
available here, because the harder one is invisible until the model is being trained.

| | **Training corpus** | **Reference corpus** |
|---|---|---|
| Feeds | Pipeline steps 2–6 (segment → NER → classify → features → **score**) | Pipeline step 7 (retrieval) |
| Needs labels? | **Yes**, and this is the gate | **No**. Clean clause text and type is enough |
| Status today | Steps 2–5 solved by CUAD. **Step 6 is blocked.** | Effectively solved. Buildable this week. |
| Open item | **O-005**: risk-labeling scheme | None |

**The blocking fact:** CUAD labels clause *presence and location*, not clause *risk*. It tells you
where the indemnification clause is. It does not tell you whether that indemnification clause is
bad for your client. Feature columns without a target variable cannot train a model.

---

**PART 1: TRAINING CORPUS**

**1.1 CUAD: WHAT IT ACTUALLY PROVIDES**

| Property | Value |
|---|---|
| Full name | Contract Understanding Atticus Dataset |
| Publisher | The Atticus Project |
| Size | ~510 real commercial contracts, ~13,000 annotated clause spans |
| Label set | 41 clause categories (indemnification, IP ownership, liability cap, termination, governing law, payment terms, …) |
| Format | SQuAD-style JSON annotations + raw contract text. The full archive also carries source PDFs |
| Provenance | Contracts sourced from SEC EDGAR filings |
| License | CC BY 4.0, commercial use permitted **with attribution** |
| Cost | $0 |

**How to acquire it.**

```bash
pip install datasets
python -c "from datasets import load_dataset; d = load_dataset('theatticusproject/cuad-qa'); print(d)"
```

Or download the archive directly from the Atticus Project site, the `TheAtticusProject/cuad`
GitHub repository, or Zenodo. The annotation JSON is small, while the full archive with PDFs is
roughly a gigabyte. **Steps 2–5 need only the JSON plus extracted contract text.** Pull the PDFs
only if OCR work (L-04) starts.

Record the license and version in the repo. A client will eventually ask what the model was
trained on, and "CC BY 4.0, attributed" is a good answer to have ready.

**1.2 WHAT CUAD TRAINS, AND WHAT IT DOES NOT**

| Pipeline step | Trainable on CUAD as-is? |
|---|---|
| [2] Clause segmentation | Yes, annotated spans give ground-truth boundaries |
| [3] NER | Yes, plus spaCy's pretrained entities |
| [4] Clause type classification | **Yes, this is exactly what CUAD is for** |
| [5] Feature assembly | Yes, features derive from steps 2–4 |
| [6] **Risk scoring** | **No. No risk labels exist.** → O-005 |

**1.3 THE RISK-LABELING PROBLEM: O-005**

Three routes to a risk target variable. None is free, and the first is the most honest.

| Route | What it costs | What it buys | Risk |
|---|---|---|---|
| **A. Attorney-labeled subset** | The owner's time, or a few paid hours from a client attorney. ~150–300 clauses. | Real ground truth. The only route that produces a defensible claim. | Slow, small n, single-annotator bias |
| **B. Derive from clause presence/absence** | Cheap. "Contract lacks a liability cap" is a fact CUAD already encodes. | A weak but genuine signal, available immediately | Only captures *missing* clauses, not *unfavorable* ones |
| **C. LLM-assisted labeling with attorney adjudication** | Moderate. Claude proposes labels, an attorney reviews and corrects a sample. | Scales A without fully surrendering ground truth | Inherits Claude's biases and requires measuring agreement, not assuming it |

**Recommended sequence:** B to get a working end-to-end pipeline and a baseline, then C to scale,
with A as the adjudication set that measures whether C is trustworthy. Never ship a risk score
whose labels came only from an LLM. That is the circularity trap described in 1.4.

**1.4 SYNTHETIC AUGMENTATION, AND THE TRAP IN IT**

Generating contracts with Claude to cover underrepresented edge cases is sound. **Labeling those
synthetics with rule-based scoring is not.** If a rule says "uncapped liability → high risk" and
that rule produces the training label, XGBoost learns the rule and nothing else: a heuristic
reimplemented as a model, with worse accuracy, more moving parts, and a misleading claim attached.

Synthetic data is legitimate for:
- **Class balance:** CUAD is thin on some of the 41 clause types
- **Segmentation and classification robustness** (steps 2–4), where the label is clause *type*,
  which is not circular
- **Adversarial cases:** clauses deliberately written to be near-misses

Synthetic data is not legitimate as the source of **risk** labels (step 6) unless a human
adjudicates them. Target ~200–300 synthetic contracts, and keep them flagged as synthetic in the
manifest so their contribution to any metric can be isolated.

**1.5 CLIENT CONTRACTS: THE EVENTUAL MOAT, WITH CONDITIONS**

Two law-firm clients are the long-term data asset. Conditions that must be met first, none of
which are engineering problems:

- **Explicit written consent in the engagement letter.** Training a shared model on one firm's
  contracts touches privilege and conflicts of interest. "Position it to clients" is not a
  substitute for a signed term.
- **Per-client isolation of training data**, consistent with D-002. A model trained on Firm A's
  contracts and served to Firm B needs its own analysis before it exists, not after.
- **PII anonymization before any contract leaves client-controlled storage.** Note: the Bedrock +
  Comprehend pipeline referenced in the original plan **does not exist**. Both AWS accounts were
  verified empty on 2026-09-08. It is unbuilt work, not an available capability.
- **Outcome logging** (clean / disputed / renegotiated / litigated) is what would eventually give
  a *real* risk label (the strongest version of O-005, and years out).

Target: 50–100 labeled real contracts as a validation set before this becomes a primary corpus.


**1.6 PUBLIC SOURCES: EXPANSION**

| Source | Provides | Notes |
|---|---|---|
| **EDGAR (SEC)** | Public-company contracts, bulk download | Same provenance as CUAD, and the natural way to grow Index A |
| **CourtListener** (Free Law Project) | Case outcomes linked to contract disputes | The long path toward outcome-based labels |
| **Colorado state court records** | Jurisdiction-specific dispute patterns | Aligns with the Colorado AI Act positioning |

---

**PART 2: REFERENCE CORPUS (RETRIEVAL)**

Needs **no labels**. This is why it is nearly solved while Part 1 is blocked. Design: D-013.
Structure: `ARCHITECTURE.md` §8.

**2.1 INDEX A: MARKET BASELINE**

Built from CUAD clause spans, embedded with `sentence-transformers`, grouped by clause type,
stored in Postgres + pgvector. Answers *"how does the market write this clause?"* and supports
statements like *"this liability cap is more aggressive than most in a 510-contract reference
set"*, with no client and no acquisition cost. Extend later with EDGAR.

**Built only from the CUAD training split.** → D-006

**Clause span lengths (training split, measured 2026-09-09).** These are why Index A applies no
chunking: CUAD spans are attorney-drawn clause boundaries and already fit the embedding model.

| Spans | Median | p95 | p99 | Max | Over model limit (384 word-pieces) |
|---|---|---|---|---|---|
| 9,736 | 31 words | 117 | 200 | 461 | 8 spans (0.1%) |

**Excluded from Index A:** `Document Name`, `Parties`, `Agreement Date`, `Effective Date`, because
47-83% of their spans are under 5 words. They are metadata, not clause language. Floor of 5 words
applied to all remaining types. 9,736 spans → 6,911 indexed.

**2.2 INDEX B: FIRM PLAYBOOK**

Hand-authored now: ~12–15 clause types relevant to construction and patent work, each with three
variants (**preferred**, **acceptable fallback**, **unacceptable**) for roughly 45 clauses total.
An afternoon of work, not a data acquisition project.

This is not a demo shortcut. Playbooks are what the commercial tools are: Kira, Luminance and
LegalOn are all playbook-driven. When a client lands, their playbook replaces the synthetic one,
and that replacement *is* the onboarding step being sold.

| Field | Purpose |
|---|---|
| `clause_type` | Joins to the step-4 classifier output |
| `variant` | `preferred` / `fallback` / `unacceptable` |
| `text` | The clause language itself |
| `rationale` | One line: why this variant sits where it does |
| `source` | `synthetic-playbook-v1` or the client identifier |

---

**PART 3: SPLITS AND HYGIENE**

**Binding rule (D-006):** split CUAD **by contract**, never by clause. One split function, one
seed, one manifest of contract IDs per split, written to disk and version-controlled. The training
pipeline and the index builder both read that manifest, and neither computes its own.

| Split | Share (target) | Used for |
|---|---|---|
| Train | 70% | Model fitting **and** the Index A retrieval corpus |
| Validation | 15% | Hyperparameter selection, threshold calibration |
| Test | 15% | Final evaluation only. Touched once. **Never indexed.** |

**Why clause-level splitting fails:** clauses from one contract share drafting style, defined
terms, and party names. A clause-level split leaks the same document across train and test through
a different door than indexing does, with the same result.

**Test to write before either component exists:** assert that the intersection of the retrieval
index manifest and the test manifest is empty.

---

**PART 4: EVALUATION**

Retrieval does not evaluate the model. These do:

| Target | Metric | Baseline to beat |
|---|---|---|
| Clause type classification | Macro-F1, plus per-class F1 (the 41 classes are imbalanced) | Majority class and TF-IDF + logistic regression |
| Clause risk score | Spearman correlation against the attorney-labeled adjudication set | The rule-based heuristic from 1.4. **If XGBoost cannot beat the rules, ship the rules.** |
| Contract aggregate score | Ranking quality against attorney ordering of a held-out set | Random ordering |
| Feature attribution | SHAP values, surfaced in the UI | n/a |

Track every run in MLflow: split manifest hash, feature set version, hyperparameters, metrics.
Without the manifest hash, a metric cannot be reproduced or trusted.

---

**PART 5: ACQUISITION CHECKLIST**

| # | Task | Blocked by | Cost |
|---|---|---|---|
| 1 | Download CUAD, record license and version | None | $0 |
| 2 | ~~Write the split function + manifest (D-006)~~ **DONE 2026-09-09**: `backend/scripts/02_split_corpus.py` → `data/splits/manifest_v1.json` (seed 42, 357/76/77, `splits_sha256` `a22fb878…`) | None | $0 |
| 3 | ~~Extract clause text and types from CUAD annotations~~ **DONE 2026-09-09**: `backend/scripts/03_extract_clauses.py` → `data/clauses/*.jsonl` (6,911 train / 1,545 val / 1,317 test, 37 types) | 1 | $0 |
| 4 | ~~Build Index A from the training split~~ **DONE 2026-09-09**: `backend/scripts/04_build_index_a.py` → `index_a_clauses` in pgvector (6,911 clauses, 335 contracts, 768-dim) | 2, 3 | $0 |
| 4a | ~~Coverage gate on Index A retrieval~~ **DONE 2026-10-01**: `index_a_coverage` + `retrieve_comparables()`, 8 types below 30 contracts → D-015 | 4 | $0 |
| 5 | ~~Author the ~45-clause firm playbook (Index B)~~ **DRAFTED 2026-10-15**: `data/playbook/ip_license_licensor_v1.json`, licensor side. **Awaits attorney review** (D-018, D-020) | None | $0 |
| 6 | Train steps 2–5 (segmentation, NER, classification). **Classification (step 4) DONE 2026-10-01**, TF-IDF macro-F1 0.672 on validation → D-016. **Segmentation (step 2) DONE 2026-10-15**, 95.7% of validation attorney spans kept whole. Classifier retrained on segments, macro-F1 0.520 (D-019). NER remains | 3 | $0 |
| 7 | ~~Rule-based risk baseline (route B)~~ **DONE 2026-10-15**: `risk_rules.py`, 23 rules + 5 missing-clause checks. Accuracy unmeasured until O-005 (D-021) | 3 | $0 |
| 8 | **Decide the risk-labeling scheme** | None | **O-005, the gate** |
| 9 | Attorney-labeled adjudication set (~150–300 clauses) | 8 | The owner's time or a few paid attorney hours |
| 10 | Train and evaluate XGBoost (step 6) | 8, 9 | $0 |

Items 1–7 can start immediately. Item 8 is the only genuine blocker, and it is a decision, not a
build.
