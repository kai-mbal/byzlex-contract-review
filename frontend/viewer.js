// frontend/viewer.js [ES module]
// What: The side-by-side document viewer. It renders the uploaded file in the browser, then finds
//       and highlights a clause or quote the attorney clicks in the review.
// Why: Lets the reviewer check every AI statement against the real document, not our extraction
//      of it. The file never leaves the browser again, and nothing is uploaded or stored. → D-028
// How it fits: Loaded by index.html as a module and exposes window.byzViewer. PDF via vendored PDF.js;
//      DOCX via vendored docx-preview (a classic script, loaded first, that sets window.docx).
//
// Locating is a text search, not a lookup: the server's text (pypdf) and the viewer's text
// (PDF.js) differ in spacing, punctuation and ligatures, so both sides are reduced to letters and
// digits before matching. A miss is reported as a miss, never highlighted as a guess (D-023).

import * as pdfjsLib from "./vendor/pdfjs/pdf.min.mjs";

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL("./vendor/pdfjs/pdf.worker.min.mjs", import.meta.url).href;
const STANDARD_FONTS = new URL("./vendor/pdfjs/standard_fonts/", import.meta.url).href;

const ANCHOR = 60;          // characters matched at each end when a long clause has no exact match
const MIN_NEEDLE = 4;       // shorter normalized text is too ambiguous to search for

let current = { file: null, ready: null, index: null, last: null };

// ── normalization: keep letters and digits only, lower-cased, ligatures expanded ─────────────
const KEEP = /[\p{L}\p{N}]/u;
function normChars(ch) {
  return ch.normalize("NFKC").toLowerCase().split("").filter(c => KEEP.test(c)).join("");
}
export function normalize(text) {
  let out = "";
  for (const ch of text) out += normChars(ch);
  return out;
}

// Every kept character of the rendered text, with the text node and offset it came from.
function buildIndex(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let norm = "";
  const map = [];
  for (let node; (node = walker.nextNode()); ) {
    const value = node.nodeValue;
    for (let i = 0; i < value.length; i++) {
      for (const c of normChars(value[i])) {
        norm += c;
        map.push([node, i]);
      }
    }
  }
  return { norm, map };
}

function findAll(hay, needle, lo, hi) {
  const hits = [];
  for (let i = hay.indexOf(needle, lo); i !== -1 && i + needle.length <= hi; i = hay.indexOf(needle, i + 1)) hits.push(i);
  return hits;
}

/**
 * Where `text` is in the rendered document, as ranges over index.norm.
 *   exact     one exact match
 *   multiple  the same text appears in several places, all are returned
 *   anchored  a long clause whose opening and closing words each match once, in order. The
 *             span between may include a page header the server's text did not have
 *   not_found nothing reliable
 * Example: locate("The Licensee shall pay…") -> { status: "exact", ranges: [[1042, 1310]] }
 */
function locate(text, lo = 0, hi = Infinity) {
  const hay = current.index.norm;
  hi = Math.min(hi, hay.length);
  const needle = normalize(text);
  if (needle.length < MIN_NEEDLE) return { status: "not_found", ranges: [] };

  const hits = findAll(hay, needle, lo, hi);
  if (hits.length) {
    return { status: hits.length === 1 ? "exact" : "multiple", ranges: hits.map(s => [s, s + needle.length]) };
  }
  if (needle.length >= ANCHOR * 2) {
    const heads = findAll(hay, needle.slice(0, ANCHOR), lo, hi);
    const tails = findAll(hay, needle.slice(-ANCHOR), lo, hi);
    if (heads.length === 1 && tails.length === 1) {
      const [start, end] = [heads[0], tails[0] + ANCHOR];
      // The span may hold extra text (headers, footers), but not more than half again the clause.
      if (end > start && end - start <= needle.length * 1.5 + 200) return { status: "anchored", ranges: [[start, end]] };
    }
  }
  return { status: "not_found", ranges: [] };
}

// ── highlight: draw boxes over the text, so the rendered DOM (and the index) is never changed ──
function rectsFor([start, end]) {
  const { map } = current.index;
  const rects = [];
  let i = start;
  while (i < end) {
    const node = map[i][0];
    const first = map[i][1];
    let last = first;
    while (i < end && map[i][0] === node) { last = map[i][1]; i++; }
    const range = document.createRange();
    range.setStart(node, first);
    range.setEnd(node, last + 1);
    rects.push(...range.getClientRects());
  }
  return rects;
}

// PDF.js gives one box per word or run. Join boxes on the same line into one band so the
// highlight reads as a passage, not confetti.
function mergeLines(rects) {
  const lines = [];
  for (const r of [...rects].filter(r => r.width >= 1 && r.height >= 1).sort((a, b) => a.top - b.top || a.left - b.left)) {
    const line = lines.find(l => Math.abs(l.top - r.top) < r.height * 0.5 && r.left - l.right < 40 && l.left - r.right < 40);
    if (line) {
      line.left = Math.min(line.left, r.left); line.right = Math.max(line.right, r.right);
      line.top = Math.min(line.top, r.top); line.bottom = Math.max(line.bottom, r.bottom);
    } else {
      lines.push({ left: r.left, right: r.right, top: r.top, bottom: r.bottom });
    }
  }
  return lines.map(l => ({ left: l.left, top: l.top, width: l.right - l.left, height: l.bottom - l.top }));
}

function paint(ranges) {
  const pages = document.getElementById("doc-pages");
  const layer = document.getElementById("doc-highlights");
  layer.innerHTML = "";
  const origin = pages.getBoundingClientRect();
  let firstTop = null;
  for (const r of ranges) {
    for (const rect of mergeLines(rectsFor(r))) {
      const top = rect.top - origin.top + pages.scrollTop;
      const box = document.createElement("div");
      box.className = "byz-hl";
      Object.assign(box.style, {
        top: `${top}px`, left: `${rect.left - origin.left + pages.scrollLeft}px`,
        width: `${rect.width}px`, height: `${rect.height}px`,
      });
      layer.appendChild(box);
      if (firstTop === null || top < firstTop) firstTop = top;
    }
  }
  if (firstTop !== null) pages.scrollTo({ top: Math.max(0, firstTop - 80), behavior: "smooth" });
}

// ── rendering ────────────────────────────────────────────────────────────────────────────────
async function renderPdf(file, pages) {
  const data = new Uint8Array(await file.arrayBuffer());
  // isEvalSupported:false: never compile code from inside a document (hardening, CVE-2024-4367).
  const pdf = await pdfjsLib.getDocument({ data, isEvalSupported: false, standardFontDataUrl: STANDARD_FONTS }).promise;
  const width = pages.clientWidth - 32;
  const ratio = window.devicePixelRatio || 1;
  for (let n = 1; n <= pdf.numPages; n++) {
    const page = await pdf.getPage(n);
    const scale = width / page.getViewport({ scale: 1 }).width;
    const viewport = page.getViewport({ scale });

    const wrap = document.createElement("div");
    wrap.className = "byz-page";
    wrap.style.setProperty("--total-scale-factor", scale);
    Object.assign(wrap.style, { width: `${viewport.width}px`, height: `${viewport.height}px` });

    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(viewport.width * ratio);
    canvas.height = Math.floor(viewport.height * ratio);
    Object.assign(canvas.style, { width: `${viewport.width}px`, height: `${viewport.height}px` });
    const text = document.createElement("div");
    text.className = "textLayer";
    wrap.append(canvas, text);
    pages.appendChild(wrap);

    await page.render({
      canvas, canvasContext: canvas.getContext("2d"), viewport,
      transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : undefined,
    }).promise;
    await new pdfjsLib.TextLayer({ textContentSource: page.streamTextContent(), container: text, viewport }).render();
  }
}

async function renderDocx(file, pages) {
  const host = document.createElement("div");
  host.className = "byz-docx";
  pages.appendChild(host);
  await window.docx.renderAsync(file, host, document.getElementById("doc-styles"), {
    inWrapper: false, ignoreWidth: true, ignoreHeight: true, breakPages: true,
    renderHeaders: true, renderFooters: true, experimental: false, useBase64URL: true,
  });
  // The document's links are content, not navigation: a crafted file can carry javascript: URLs.
  host.querySelectorAll("a").forEach(a => { a.removeAttribute("href"); a.removeAttribute("target"); });
}

async function render(file) {
  const pages = document.getElementById("doc-pages");
  pages.querySelectorAll(".byz-page, .byz-docx").forEach(el => el.remove());
  document.getElementById("doc-styles").innerHTML = "";
  document.getElementById("doc-highlights").innerHTML = "";
  if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) {
    await renderPdf(file, pages);
  } else if (/\.docx$/i.test(file.name) || file.type.includes("wordprocessingml")) {
    if (!window.docx) throw new Error("Word viewer did not load.");
    await renderDocx(file, pages);
  } else {
    throw new Error("This file type has no document view yet.");
  }
  current.index = buildIndex(pages);
}

// ── public API (window.byzViewer) ─────────────────────────────────────────────────────────────
const MESSAGES = {
  exact: "Highlighted in the document.",
  multiple: n => `This text appears in ${n} places. All are highlighted.`,
  anchored: "Located by its opening and closing words. Text between them (such as a page header) is included in the highlight.",
  not_found: "Couldn't locate this in the document view. The text on the left is from our extraction. Read the document directly to confirm.",
};

function setStatus(text, warn = false) {
  const el = document.getElementById("doc-status");
  el.textContent = text;
  el.className = warn ? "warn" : "";
}

/** Render `file` if it is not already showing. Resolves once text can be searched. */
function load(file) {
  if (current.file !== file) {
    current = { file, ready: null, index: null, last: null };
    setStatus("Rendering document…");
    current.ready = render(file).then(
      () => setStatus(`${file.name} · click "View in document" on any clause or finding.`),
      err => { setStatus(err.message || "Could not render this document.", true); throw err; },
    );
  }
  return current.ready;
}

/**
 * Highlight `text`. If `within` (the clause it belongs to) is given and found, search only there,
 * so a short quote like "irrevocable" lands on the right clause.
 */
async function show(file, text, within = null) {
  await load(file);
  let lo = 0, hi = Infinity, scoped = false;
  if (within) {
    const clause = locate(within);
    if (clause.status === "exact" || clause.status === "anchored") { [lo, hi] = clause.ranges[0]; scoped = true; }
  }
  let found = locate(text, lo, hi);
  if (scoped && found.status === "not_found") found = locate(text);  // clause found, quote not in it: whole doc
  current.last = { text, within };
  paint(found.ranges);
  const msg = MESSAGES[found.status];
  setStatus(typeof msg === "function" ? msg(found.ranges.length) : msg, found.status !== "exact");
  return found.status;
}

// Highlights are positioned in pixels, and a resize moves the text, so redraw the last one.
let resizeTimer;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    if (current.last && current.file) {
      const { text, within } = current.last;
      show(current.file, text, within);
    }
  }, 200);
});

window.byzViewer = { load, show, normalize, _locate: (t, lo, hi) => locate(t, lo, hi) };
