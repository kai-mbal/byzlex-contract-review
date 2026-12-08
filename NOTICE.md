# Notices and attribution

**DATASET: CUAD**

This project uses the **Contract Understanding Atticus Dataset (CUAD) v1**, created by **The Atticus Project** and licensed under the **Creative Commons Attribution 4.0 International licence (CC BY 4.0)**, https://creativecommons.org/licenses/by/4.0/.

Source: https://www.atticusprojectai.org/cuad

Citation: Dan Hendrycks, Collin Burns, Anya Chen and Spencer Ball. "CUAD: An Expert-Annotated NLP Dataset for Legal Contract Review." NeurIPS 2021 Datasets and Benchmarks Track.

How CUAD is used here, and what was changed:

| Use | What is in this repository |
|---|---|
| Split by contract into training, validation and test sets | Contract titles and checksums only, in `data/splits/manifest_v1.json` |
| Clause classifier trained and evaluated | Evaluation results only, in `data/results/`. Trained models are not included. |
| Market comparison index built from training contracts | Not included. Built locally by `backend/scripts/04_build_index_a.py`. Clause excerpts are shown in the app at run time. |
| Sample document | `samples/ip_license/virtuoso_jhu_patent_license.docx`, a contract from the CUAD validation split, provided as a Word file |
| Locate-rate test | 10 CUAD validation PDFs, downloaded at test time and not included |

The CUAD annotations and contract texts themselves are not redistributed in this repository. CUAD's contracts are public filings from the SEC's EDGAR system. The Atticus Project does not endorse this project.

**THIRD-PARTY CODE AND FONTS INCLUDED IN THIS REPOSITORY**

Copied unmodified into `frontend/vendor/`, each with its licence file alongside.

| Component | Version | Licence |
|---|---|---|
| PDF.js (Mozilla) | 6.5.438 | Apache License 2.0 |
| docx-preview | 0.4.1 | Apache License 2.0 |
| JSZip | 3.10.2 | MIT (chosen from MIT or GPL-3.0) |
| Rubik font | v31 | SIL Open Font License 1.1 |
| DM Sans font | v17 | SIL Open Font License 1.1 |
| Source Serif 4 font | v15 | SIL Open Font License 1.1 |

**PYTHON DEPENDENCIES**

Installed from PyPI by `requirements.txt` and not included in this repository: FastAPI, Uvicorn, python-multipart, pypdf, python-docx, anthropic, python-dotenv, pytest, sentence-transformers, psycopg, pgvector, scikit-learn and prometheus-client, each under its own licence. The embedding model `sentence-transformers/all-mpnet-base-v2` is downloaded at build time under the Apache License 2.0.

**SYNTHETIC SAMPLE**

`samples/ip_license/SYNTHETIC_marsh_apex_patent_license.pdf` is fictional, written for this project. Any resemblance of its parties to real people or companies is unintended.
