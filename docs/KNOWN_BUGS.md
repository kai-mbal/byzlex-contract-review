# Byzlex: Known Bugs

Open defects and rough edges. Fixed items are removed.

| ID | Area | Symptom | Severity | Status |
|---|---|---|---|---|
| None | n/a | No open bugs recorded. | n/a | n/a |

---

**FIXED (HISTORICAL)**

| Date | Area | Bug | Fix |
|---|---|---|---|
| 2026-05-02 | `claude_service.py` | `elapsed` timer captured only extraction time, not the Claude pipeline | Moved timer into `run_full_analysis` |
| 2026-05-02 | `claude_service.py` | `max_tokens=1024` truncated Claude's JSON mid-string, so dates and risks silently returned empty | Raised to 4096, added debug logging |
| 2026-05-02 | `claude_service.py` | Claude prefixed summaries with a `## Document Summary` markdown heading | Explicit prompt instruction |
| 2026-05-02 | `frontend/index.html` | Source tooltip clipped by `overflow-x-auto` table container | Switched `position: absolute` → `fixed` with JS `getBoundingClientRect()` |
| 2026-05-02 | `frontend/index.html` | Apostrophes in snippets broke inline JS string attributes | Moved text to `data-snippet`, read via `el.dataset.snippet` |
