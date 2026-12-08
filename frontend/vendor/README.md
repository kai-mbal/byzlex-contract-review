# Vendored third-party code

Copied in, not loaded from a CDN, so a page that handles privileged documents runs no code
fetched from a third party at run time, and works offline. → D-028

| Folder | Package | Version | Licence | Files taken |
|---|---|---|---|---|
| `pdfjs/` | pdfjs-dist (Mozilla PDF.js) | 6.5.438 | Apache-2.0 (`pdfjs/LICENSE`) | `build/pdf.min.mjs`, `build/pdf.worker.min.mjs`, `web/pdf_viewer.css`, `standard_fonts/` |
| `docx-preview/` | docx-preview | 0.4.1 | Apache-2.0 (`docx-preview/LICENSE`) | `dist/docx-preview.min.js` |
| `jszip/` | JSZip (required by docx-preview) | 3.10.2 | MIT, chosen from MIT OR GPL-3.0 (`jszip/LICENSE.md`) | `dist/jszip.min.js` |
| `fonts/` | Rubik · DM Sans · Source Serif 4 (Google Fonts, latin subset, variable weight) | Rubik v31 · DM Sans v17 · Source Serif 4 v15 | SIL OFL 1.1 (`fonts/OFL-*.txt`) | one `.woff2` each, from fonts.gstatic.com |

Unmodified. To update: `npm i pdfjs-dist@<version>` in a scratch folder, copy the same files, run
`npm audit`, and re-run the locate-rate check in `ARCHITECTURE.md` §7.10.
