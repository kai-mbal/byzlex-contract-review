// frontend/app.js
// What: Behaviour for the Contract Review page: upload, render the review workspace, record an
//       attorney's decision on every finding, sign off, and drive the side-by-side document view.
// Why: Every finding is a draft until an attorney decides on it. Decisions and sign-off are written
//      to the hash-chained audit log by the API (D-026). The document view is viewer.js (D-028).
// How it fits: Loaded by index.html after viewer.js. Talks to POST /analyze and the review API
//      (/analyses/{id}/decisions, /signoff, /audit/verify). Clicks are handled in one place, by
//      data-act attributes, so no document text or id is ever spliced into an inline handler.

const API = location.protocol === "file:" ? "http://localhost:8000" : "";

let selectedFile = null;  // chosen in the upload card
let docFile = null;       // the file the current result came from, set only when analysis succeeds
let lastData = null;      // the AnalysisResult being reviewed
let items = [];           // every finding, flattened: AI risks, rule findings, missing clauses
let selected = null;      // { kind: "finding", id } or { kind: "clause", index }
let filter = "all";
let editing = null;       // finding id whose edit box is open
const expandedRuns = new Set();  // runs of clean clauses the reader opened
let review = { id: null, decisions: {}, edited: {}, signedOff: false };

const $ = id => document.getElementById(id);
const SEV = ["high", "medium", "low"];
const SEV_LABEL = { high: "High", medium: "Medium", low: "Low" };
const CAT_LABEL = { deadline: "Deadline", missing_document: "Missing document", ambiguous_language: "Ambiguous language",
  compliance: "Compliance", liability: "Liability", other: "Other" };
const DECISION_LABEL = { accept: "Accepted", reject: "Rejected", edit: "Edited" };
const MARK = { accept: "✓", reject: "✕", edit: "✎" };
// Status wording never says "safe" or "low risk": no findings means our checks did not fire (D-023).
const STATUS = {
  flagged: ["Flagged", "A rule or the AI review raised something on this clause."],
  checked: ["Checked · no findings", "The rules for this clause type ran and none fired. That is not a judgment that the clause is safe."],
  no_checks: ["No checks for this type", "The clause type was recognized, but no rule is written for it yet. Nothing was checked."],
  not_recognized: ["Not recognized · read it yourself", "The model could not confidently type this clause, so no rules ran. Review it manually."],
};
const TIER = { market: "Market evidence", limited: "Limited evidence", insufficient: "Insufficient evidence" };
const POSITION = { preferred: "Preferred", fallback: "Fallback", unacceptable: "Walk-away" };

// ── upload ────────────────────────────────────────────────────────────────────────────────────
const fileInput = $("file-input"), dropZone = $("drop-zone");
fileInput.addEventListener("change", () => fileInput.files[0] && selectFile(fileInput.files[0]));
dropZone.addEventListener("dragover", e => { e.preventDefault(); dropZone.classList.add("over"); });
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("over"));
dropZone.addEventListener("drop", e => {
  e.preventDefault(); dropZone.classList.remove("over");
  if (e.dataTransfer.files[0]) selectFile(e.dataTransfer.files[0]);
});

function selectFile(f) {
  selectedFile = f;
  $("drop-label").textContent = `Selected: ${f.name}`;
  $("analyze-btn").disabled = false;
  hideError();
}

async function runAnalysis() {
  if (!selectedFile) return;
  hideError();
  setLoading(true);
  const form = new FormData();
  form.append("file", selectedFile);
  try {
    const res = await fetch(`${API}/analyze`, { method: "POST", body: form });
    const data = await res.json();
    if (!res.ok) return showError(data.detail || `Error ${res.status}`);
    docFile = selectedFile;
    renderResults(data);
  } catch {
    showError("Could not reach the backend. Make sure uvicorn is running on port 8000.");
  } finally {
    setLoading(false);
  }
}

// ── building the review ───────────────────────────────────────────────────────────────────────
// "3.1 Royalty. Licensee shall…" -> "§ 3.1", and a clause with no leading number -> "Clause 4".
function secLabel(c) {
  const m = c.text.match(/^\s*(?:section\s+|§\s*)?(\d{1,2}(?:\.\d{1,2}){0,3})(?=[.):\s])/i);
  return m ? `§ ${m[1]}` : `Clause ${c.index + 1}`;
}
// PDF text keeps the page's hard line breaks. Join single breaks so clauses read as prose,
// keep blank lines as paragraph breaks. Display only: search and verification use the original.
const prose = t => String(t ?? "").replace(/([^\n])\n(?!\n)/g, "$1 ").replace(/\n{3,}/g, "\n\n");
const clauseAt = i => (lastData.clauses || []).find(c => c.index === i);
const itemById = id => items.find(it => it.id === id);

function buildItems(data) {
  const out = [];
  (data.risks || []).forEach(r => out.push({ id: r.finding_id, source: "ai", severity: r.severity, title: r.description,
    quote: r.source_snippet, clauseIndex: r.clause_index ?? null, category: r.category }));
  (data.clauses || []).forEach(c => (c.findings || []).forEach(f => out.push({ id: f.finding_id, source: "rule",
    severity: f.severity, title: f.finding, quote: f.evidence, clauseIndex: c.index, rule: f })));
  (data.missing_clauses || []).forEach(f => out.push({ id: f.finding_id, source: "missing", severity: f.severity,
    title: f.finding, quote: null, clauseIndex: null, rule: f }));
  const pos = it => it.clauseIndex ?? Infinity;
  return out.filter(it => it.id).sort((a, b) => SEV.indexOf(a.severity) - SEV.indexOf(b.severity) || pos(a) - pos(b));
}

function whereLabel(it) {
  if (it.source === "missing") return "Missing clause";
  if (it.clauseIndex === null) return "Whole document";
  return secLabel(clauseAt(it.clauseIndex));
}

function renderResults(data) {
  lastData = data;
  items = buildItems(data);
  review = { id: data.analysis_id || null, decisions: {}, edited: {}, signedOff: false };
  filter = "all"; editing = null; expandedRuns.clear();
  selected = items.length ? { kind: "finding", id: items[0].id } : null;

  $("upload-view").classList.add("hidden");
  $("workspace").classList.remove("hidden");
  $("new-review").classList.remove("hidden");
  $("pane-toggles").classList.remove("hidden");
  $("topbar-doc").textContent = data.document_name;
  $("result-title").textContent = data.document_name;
  $("result-meta").textContent = `Analyzed in ${data.processing_time_seconds}s · ${(data.clauses || []).length} clauses`;
  $("summary-text").textContent = data.summary;
  $("playbook-status").classList.toggle("hidden", !data.playbook_status);
  $("playbook-status").textContent = `Playbook ${data.playbook_version}: ${data.playbook_status}`;
  const dropped = [];
  if (data.unverified_risks_dropped) dropped.push(`${data.unverified_risks_dropped} AI risk(s)`);
  if (data.unverified_dates_dropped) dropped.push(`${data.unverified_dates_dropped} date(s)`);
  $("drop-notes").textContent = dropped.length
    ? `Removed before display: ${dropped.join(" and ")} whose quote could not be found in the document. Everything shown quotes the document exactly.` : "";
  $("reviewer").disabled = false;
  $("signoff-controls").classList.remove("hidden");
  $("review-audit").textContent = "";
  setReviewMsg("");

  renderDates();
  refresh();
  showTab("detail");
  document.querySelector(".center").scrollTop = 0;
}

// Everything that shows a decision or the selection is redrawn from state, which is cheap at this size.
function refresh() {
  renderFilters();
  renderRail();
  renderKpis();
  renderClauses();
  renderGeneral();
  renderDetail();
  updateProgress();
}

// ── rail ──────────────────────────────────────────────────────────────────────────────────────
const undecided = it => !review.decisions[it.id];
const FILTERS = [["all", "All", () => true], ...SEV.map(s => [s, SEV_LABEL[s], it => it.severity === s]),
  ["undecided", "Undecided", undecided]];

function renderFilters() {
  $("filters").innerHTML = FILTERS.map(([key, label, test]) => {
    const n = items.filter(test).length;
    return `<button class="filter" data-act="filter" data-filter="${key}" aria-pressed="${filter === key}">
      ${SEV.includes(key) ? `<span class="dot ${key}"></span>` : ""}${label} <span class="n">${n}</span></button>`;
  }).join("");
}

function markHtml(id) {
  const d = review.decisions[id];
  return `<span class="mark ${d || ""}" data-mark="${esc(id)}" title="${d ? DECISION_LABEL[d] : "No decision yet"}">${d ? MARK[d] : ""}</span>`;
}

function renderRail() {
  const test = FILTERS.find(f => f[0] === filter)[2];
  const shown = items.filter(test);
  $("finding-list").innerHTML = shown.length ? shown.map(it => `
    <button class="fi ${selected?.kind === "finding" && selected.id === it.id ? "selected" : ""}" data-act="select-finding" data-id="${esc(it.id)}">
      <span class="where ${it.severity}">${esc(whereLabel(it))} · ${SEV_LABEL[it.severity]}${it.source === "ai" ? ` <span class="chip chip-ai">AI</span>` : ""}</span>
      <span class="title">${esc(it.title)}</span>
      <span class="state">${markHtml(it.id)}</span>
    </button>`).join("")
    : `<p class="empty-list">${filter === "undecided" ? "Every finding has a decision." : "No findings at this level."}</p>`;
}

function renderKpis() {
  const clauses = lastData.clauses || [];
  const done = items.filter(it => !undecided(it)).length;
  const tiles = [
    ["gold", items.length, "Findings"],
    ["high", items.filter(it => it.severity === "high").length, "High severity"],
    ["", `${clauses.filter(c => c.status === "flagged").length}/${clauses.length}`, "Clauses flagged"],
    ["royal", `${done}/${items.length}`, "Decided"],
  ];
  $("kpis").innerHTML = tiles.map(([cls, v, k]) => `<div class="kpi ${cls}"><div class="v">${v}</div><div class="k">${k}</div></div>`).join("");
}

// ── clause review ─────────────────────────────────────────────────────────────────────────────
function worstSeverity(list) {
  return SEV.find(s => list.some(it => it.severity === s)) || null;
}

function clauseFindingRow(it) {
  return `<li class="cf" data-act="select-finding" data-id="${esc(it.id)}">
    <span class="dot ${it.severity}"></span>
    <span class="chip ${it.source === "ai" ? "chip-ai" : "chip-rule"}">${it.source === "ai" ? "AI" : esc(it.rule?.rule_id || "Rule")}</span>
    <span class="t">${esc(it.title)}</span>${markHtml(it.id)}</li>`;
}

function clauseCard(c) {
  const own = items.filter(it => it.clauseIndex === c.index);
  const worst = worstSeverity(own);
  const [label, tip] = STATUS[c.status] || STATUS.not_recognized;
  const shownTypes = c.types.slice(0, 2), extra = c.types.slice(2);
  const types = shownTypes.map(t => t.reliable
    ? `<span class="chip chip-type">${esc(t.clause_type)}</span>`
    : `<span class="chip chip-type unreliable" data-tip="Low reliability: this type scores ${t.validation_f1} F1 on held-out contracts. Confirm by reading the clause.">${esc(t.clause_type)} ⚠</span>`).join("") +
    (extra.length ? `<span class="chip chip-type" data-tip="Also typed as: ${esc(extra.map(t => t.clause_type).join(", "))}">+${extra.length}</span>` : "");
  const isSel = selected?.kind === "clause" && selected.index === c.index;
  return `<article id="clause-${c.index}" class="clause ${worst ? `sev-border-${worst}` : ""} ${isSel ? "selected" : ""}" data-act="select-clause" data-index="${c.index}">
    <div class="clause-head"><span class="sec">${esc(secLabel(c))}</span>
      ${c.status === "flagged" ? "" : `<span class="chip chip-status st-${c.status}" data-tip="${esc(tip)}">${label}</span>`}${types}</div>
    <p class="clause-text">${esc(prose(c.text))}</p>
    ${own.length ? `<ul class="clause-findings">${own.map(clauseFindingRow).join("")}</ul>` : ""}
  </article>`;
}

// Consecutive clauses with no findings collapse into one line, so flagged clauses stand out.
// The line still says how many were "not recognized", because those need a human read.
function quietRun(run) {
  const key = run[0].index;
  if (expandedRuns.has(key)) return `<div class="quiet-group">${run.map(clauseCard).join("")}</div>`;
  const range = run.length === 1 ? secLabel(run[0]) : `${secLabel(run[0])} – ${secLabel(run[run.length - 1])}`;
  const unread = run.filter(c => c.status === "not_recognized").length;
  return `<button class="quiet-run" data-act="expand-run" data-start="${key}">
    <span>${esc(range)} · ${run.length} clause${run.length > 1 ? "s" : ""} with no findings</span>
    ${unread ? `<span class="warn">${unread} not recognized, read ${unread > 1 ? "them" : "it"} yourself</span>` : ""}
    <span style="margin-left:auto">Show</span></button>`;
}

function renderClauses() {
  const clauses = (lastData.clauses || []).slice().sort((a, b) => a.index - b.index);
  const count = s => clauses.filter(c => c.status === s).length;
  $("clauses-meta").textContent = `${clauses.length} clauses · ${count("flagged")} flagged · ${count("checked")} checked · ` +
    `${count("no_checks")} no checks · ${count("not_recognized")} not recognized`;
  const flaggedOnly = $("flagged-only").checked;
  const html = [];
  let run = [];
  const flush = () => { if (run.length && !flaggedOnly) html.push(quietRun(run)); run = []; };
  for (const c of clauses) {
    if (c.status === "flagged") { flush(); html.push(clauseCard(c)); } else run.push(c);
  }
  flush();
  $("clauses").innerHTML = html.join("") || `<p class="note">No clauses found.</p>`;
}

function renderGeneral() {
  const general = items.filter(it => it.clauseIndex === null);
  $("general-panel").classList.toggle("hidden", general.length === 0);
  $("general-list").innerHTML = general.map(clauseFindingRow).join("");
}

function renderDates() {
  const dates = lastData.dates || [];
  $("dates-empty").classList.toggle("hidden", dates.length > 0);
  $("dates-table").classList.toggle("hidden", dates.length === 0);
  const conf = { high: "sev-low", medium: "sev-medium", low: "sev-low" };
  $("dates-body").innerHTML = dates.map((d, i) => `<tr>
    <td class="date">${esc(d.date)}</td>
    <td>${esc(d.label)}</td>
    <td><span class="chip ${d.confidence === "high" ? "chip-rule" : conf[d.confidence] || "sev-low"}">${esc(d.confidence)}</span></td>
    <td><button class="btn-link" data-act="view" data-kind="date" data-key="${i}">View in document</button>
      <span class="note" data-tip="${esc(d.source_snippet)}" style="cursor:default"> ⓘ</span></td></tr>`).join("");
}

// ── detail panel ──────────────────────────────────────────────────────────────────────────────
// The clause text with the quoted passage marked. Whitespace in the quote may differ from the
// clause (line breaks), so words are matched with flexible gaps. Long clauses show a window.
function markIn(text, quote, cls = "") {
  if (!quote) return esc(text);
  const pattern = quote.trim().split(/\s+/).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
  const m = pattern && new RegExp(pattern, "i").exec(text);
  if (!m) return esc(text);
  const pad = 420;
  const from = Math.max(0, m.index - pad), to = Math.min(text.length, m.index + m[0].length + pad);
  return (from > 0 ? "… " : "") + esc(text.slice(from, m.index)) + `<mark class="${cls}">${esc(m[0])}</mark>` +
    esc(text.slice(m.index + m[0].length, to)) + (to < text.length ? " …" : "");
}

function decisionControls(id, compact = false) {
  const d = review.decisions[id];
  const off = review.signedOff ? "disabled" : "";
  const b = (kind, label) => `<button class="btn" data-act="${kind === "edit" ? "edit-open" : "decide"}" data-id="${esc(id)}"
    data-decision="${kind}" aria-pressed="${d === kind}" ${off}>${label}</button>`;
  const buttons = `<div class="decide">${b("accept", "Accept")}${b("reject", "Reject")}${b("edit", "Edit")}</div>`;
  if (compact) return buttons;
  return `${buttons}
    ${d ? `<div class="decided-line">✓ ${DECISION_LABEL[d]}${review.edited[id] ? `: “${esc(review.edited[id])}”` : ""} · logged to the audit trail</div>` : ""}`;
}

function editBox(it) {
  if (editing !== it.id || review.signedOff) return "";
  return `<div class="edit-box"><textarea id="edit-text" rows="3" maxlength="5000">${esc(review.edited[it.id] || it.title)}</textarea>
    <div class="row"><button class="btn" data-act="edit-cancel">Cancel</button>
    <button class="btn btn-primary" data-act="edit-save" data-id="${esc(it.id)}">Save edit</button></div></div>`;
}

function marketSection(c) {
  if (!c) return "";
  if (!c.market) return c.types.length ? `<div class="d-section"><div class="eyebrow">Market comparison</div><p class="note">No comparison: no reliably predicted clause type.</p></div>` : "";
  const m = c.market;
  return `<div class="d-section market"><div class="eyebrow">Market comparison</div>
    <span class="chip ${m.tier === "market" ? "chip-rule" : "sev-medium"}">${TIER[m.tier]} · ${m.n_contracts} contracts</span>
    <p style="margin:8px 0 6px;font-size:13px">${esc(m.framing)}</p>
    <details><summary>Closest market examples (${esc(m.clause_type)})</summary>
      ${m.neighbours.map(n => `<div class="neigh"><p>${esc(n.text.length > 400 ? n.text.slice(0, 400) + "…" : n.text)}</p>
        <span class="mono">${esc(n.contract_id)} · similarity ${n.similarity}</span></div>`).join("")}</details></div>`;
}

function playbookSection(c, ref) {
  const entries = c?.playbook || [];
  if (!entries.length) return "";
  return `<div class="d-section"><div class="eyebrow">Firm playbook · ${esc(c.playbook_type)}</div>
    ${entries.map(e => `<div class="pb ${e.position}" ${e.id === ref ? `style="background:var(--ivory)"` : ""}>
      <div class="h">${POSITION[e.position]} · ${esc(e.id)}${e.id === ref ? " · cited by this finding" : ""}</div>
      <p>${esc(e.text)}</p><p class="why">${esc(e.note)}</p></div>`).join("")}</div>`;
}

// While the Document tab is open, the selected finding can still be decided from a bar above it.
function renderDocBar() {
  const it = selected?.kind === "finding" ? itemById(selected.id) : null;
  $("doc-decide").classList.toggle("hidden", !it);
  if (!it) return;
  $("doc-decide").innerHTML = `<div class="what"><span class="where ${it.severity}" style="font-size:11px;font-weight:700;color:var(--${it.severity})">
      ${esc(whereLabel(it))} · ${SEV_LABEL[it.severity]}</span><span class="t" title="${esc(it.title)}">${esc(it.title)}</span></div>
    ${decisionControls(it.id, true)}
    ${items.some(undecided) ? `<button class="btn" data-act="next">Next →</button>` : ""}`;
}

function renderDetail() {
  renderDocBar();
  const el = $("panel-detail");
  if (!selected) {
    el.innerHTML = `<div class="detail-empty"><b>Nothing selected</b>Choose a finding on the left, or a clause in the review, to see it here with the document text and your decision.</div>`;
    return;
  }
  if (selected.kind === "clause") return renderClauseDetail(el, clauseAt(selected.index));
  const it = itemById(selected.id);
  const c = it.clauseIndex !== null ? clauseAt(it.clauseIndex) : null;
  const done = items.filter(x => !undecided(x)).length;
  const source = it.source === "ai"
    ? `<span class="chip chip-ai">AI review · ${esc(CAT_LABEL[it.category] || it.category)}</span>`
    : `<span class="chip chip-rule">Rule ${esc(it.rule.rule_id)}</span>`;
  let evidence;
  if (it.source === "missing") {
    evidence = `<div class="quote" style="font-family:var(--sans);font-size:13px">No ${esc(it.rule.clause_type)} clause was detected anywhere in this document. Confirm by reading it: the detector can miss a clause worded unusually.</div>`;
  } else {
    evidence = `<div class="quote">${c ? markIn(prose(c.text), it.quote, it.source === "ai" ? "ai" : "") : `<mark class="${it.source === "ai" ? "ai" : ""}">${esc(it.quote || "")}</mark>`}</div>`;
  }
  const canView = it.quote && docFile;
  el.innerHTML = `
    <div class="d-eyebrow"><span class="where ${it.severity}">${esc(whereLabel(it))} · ${SEV_LABEL[it.severity]} severity</span>${source}</div>
    <h2 class="d-title">${esc(it.title)}</h2>
    <div class="d-section"><div class="eyebrow"><span>In the document</span>
      ${canView ? `<button class="btn" data-act="view" data-kind="finding" data-key="${esc(it.id)}">View in document</button>` : ""}</div>${evidence}</div>
    <div class="d-section"><div class="eyebrow"><span>Your decision</span><span>${done} of ${items.length} decided</span></div>
      ${decisionControls(it.id)}${editBox(it)}
      <div class="next-row"><span class="note">Each decision is logged under your name.</span>
        ${done < items.length ? `<button class="btn" data-act="next">Next undecided →</button>` : ""}</div></div>
    ${it.rule ? `<div class="d-section"><div class="eyebrow">Why it was flagged</div><dl class="kv">
      <dt>Rule</dt><dd>${esc(it.rule.rule_id)}: a fixed check written from the licensor's side</dd>
      <dt>Clause type</dt><dd>${esc(it.rule.clause_type)}</dd><dt>Playbook</dt><dd>${esc(it.rule.playbook_ref)}</dd></dl></div>` : ""}
    ${it.source === "ai" ? `<p class="note" style="margin-top:18px">Written by Claude. The quote was checked word for word against the document before display.</p>` : ""}
    ${playbookSection(c, it.rule?.playbook_ref)}
    ${marketSection(c)}`;
}

function renderClauseDetail(el, c) {
  const own = items.filter(it => it.clauseIndex === c.index);
  const [label, tip] = STATUS[c.status] || STATUS.not_recognized;
  el.innerHTML = `
    <div class="d-eyebrow"><span class="sec">${esc(secLabel(c))}</span><span class="chip chip-status st-${c.status}">${label}</span>
      ${c.types.map(t => `<span class="chip chip-type ${t.reliable ? "" : "unreliable"}">${esc(t.clause_type)}${t.reliable ? "" : " ⚠"}</span>`).join("")}</div>
    <p class="note" style="margin:0 0 4px">${esc(tip)}</p>
    <div class="d-section"><div class="eyebrow"><span>Clause text</span>
      ${docFile ? `<button class="btn" data-act="view" data-kind="clause" data-key="${c.index}">View in document</button>` : ""}</div>
      <div class="quote">${esc(prose(c.text))}</div></div>
    ${own.length ? `<div class="d-section"><div class="eyebrow">Findings on this clause</div>
      <ul class="clause-findings" style="border:0;margin:0;padding:0">${own.map(clauseFindingRow).join("")}</ul></div>` : ""}
    ${playbookSection(c)}
    ${marketSection(c)}`;
}

// ── panes: the rail and the detail panel open and close independently ──────────────────────────
// setPane("rail") toggles, setPane("detail", true) opens. The centre column widens into the space.
function setPane(which, open) {
  const ws = $("workspace"), cls = `${which}-closed`;
  const show = open ?? ws.classList.contains(cls);
  ws.classList.toggle(cls, !show);
  $(`toggle-${which}`).setAttribute("aria-pressed", String(show));
}
const paneOpen = which => !$("workspace").classList.contains(`${which}-closed`);

// ── selection, tabs and the document view (D-028) ─────────────────────────────────────────────
function select(sel) {
  selected = sel;
  setPane("detail", true);
  editing = null;
  renderRail();
  document.querySelectorAll(".clause.selected").forEach(e => e.classList.remove("selected"));
  if (sel.kind === "clause") $(`clause-${sel.index}`)?.classList.add("selected");
  renderDetail();
  const docOpen = !$("panel-document").classList.contains("hidden");
  if (docOpen) {  // keep the document in view and move the highlight to the new selection
    if (sel.kind === "clause") viewIn("clause", String(sel.index));
    else if (itemById(sel.id)?.quote) viewIn("finding", sel.id);
    else showTab("detail");
  }
}

function showTab(name) {
  const doc = name === "document";
  if (doc && !window.byzViewer) {
    setDocStatus("The document view needs the page served by the backend: open http://localhost:8000/", true);
  }
  $("panel-detail").classList.toggle("hidden", doc);
  $("panel-document").classList.toggle("hidden", !doc);
  $("tab-detail").setAttribute("aria-selected", String(!doc));
  $("tab-document").setAttribute("aria-selected", String(doc));
  $("close-doc").classList.toggle("hidden", !doc);
  if (doc && docFile && window.byzViewer) window.byzViewer.load(docFile).catch(() => {});
}

function setDocStatus(text, warn) {
  $("doc-status").textContent = text;
  $("doc-status").className = warn ? "warn" : "";
}

// Find the text for what was clicked, open the Document tab, and highlight it.
async function viewIn(kind, key) {
  if (!docFile || !lastData) return;
  let text = null, within = null, clauseIndex = null;
  if (kind === "clause") {
    const c = clauseAt(Number(key));
    text = c?.text; clauseIndex = c?.index ?? null;
  } else if (kind === "date") {
    text = lastData.dates[Number(key)]?.source_snippet;  // verified against the document (D-008)
  } else {
    const it = itemById(key);
    text = it?.quote; clauseIndex = it?.clauseIndex ?? null;
    within = clauseIndex !== null ? clauseAt(clauseIndex)?.text : null;
  }
  if (!text) return;
  document.querySelectorAll(".clause-active").forEach(el => el.classList.remove("clause-active"));
  if (clauseIndex !== null) $(`clause-${clauseIndex}`)?.classList.add("clause-active");
  setPane("detail", true);
  showTab("document");
  if (!window.byzViewer) return;
  try { await window.byzViewer.show(docFile, text, within); } catch { /* the status line already says why */ }
}

// ── attorney review (D-026) ───────────────────────────────────────────────────────────────────
function reviewerName() {
  const name = $("reviewer").value.trim();
  if (!name) {
    setReviewMsg("Enter your name under Attorney sign-off first. Every decision is logged under it.", true);
    $("reviewer").focus();
  }
  return name;
}

async function decide(id, decision, editedText = null) {
  const reviewer = reviewerName();
  if (!reviewer) return;
  const res = await reviewPost("decisions", { finding_id: id, decision, reviewer, edited_text: editedText });
  if (!res) return;
  review.decisions[id] = decision;
  if (decision === "edit") review.edited[id] = editedText; else delete review.edited[id];
  editing = null;
  setReviewMsg("");
  $("review-audit").textContent = `Last entry #${res.audit_id} · ${res.hash.slice(0, 16)}…`;
  refresh();
}

// The next finding without a decision, after the current one in rail order, wrapping around.
function jumpToUndecided() {
  const open = items.filter(undecided);
  if (!open.length) return;
  const at = selected?.kind === "finding" ? items.findIndex(it => it.id === selected.id) : -1;
  const next = items.slice(at + 1).find(undecided) || open[0];
  const test = FILTERS.find(f => f[0] === filter)[2];
  if (!test(next)) { filter = "undecided"; renderFilters(); }
  select({ kind: "finding", id: next.id });
  document.querySelector(`.fi[data-id="${CSS.escape(next.id)}"]`)?.scrollIntoView({ block: "nearest" });
  if (next.clauseIndex !== null) $(`clause-${next.clauseIndex}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
}

async function signOff() {
  const reviewer = reviewerName();
  if (!reviewer) return;
  const res = await reviewPost("signoff", { reviewer });
  if (!res) return;
  review.signedOff = true;
  $("reviewer").disabled = true;
  $("signoff-controls").classList.add("hidden");
  refresh();
  const counts = Object.entries(res.decisions).map(([k, v]) => `${v} ${k}`).join(", ") || "no findings";
  setReviewMsg(`Signed off by ${reviewer} (${counts}). Decisions are now closed.`, false);
  $("review-audit").textContent = `Sign-off entry #${res.audit_id} · ${res.hash.slice(0, 16)}…`;
}

// POST to the review API. Shows the server's refusal (e.g. "2 finding(s) have no decision") as-is.
async function reviewPost(path, body) {
  try {
    const r = await fetch(`${API}/analyses/${review.id}/${path}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const data = await r.json();
    if (!r.ok) {
      const detail = Array.isArray(data.detail) ? data.detail.map(e => e.msg).join("; ") : data.detail;
      setReviewMsg(detail || `Error ${r.status}`, true);
      return null;
    }
    return data;
  } catch {
    setReviewMsg("Could not reach the backend. The decision was not recorded.", true);
    return null;
  }
}

async function verifyChain() {
  try {
    const v = await (await fetch(`${API}/audit/verify`)).json();
    if (v.ok) setReviewMsg(`Audit log intact: ${v.rows} entries, every link verified. Head ${String(v.head_hash).slice(0, 16)}…`, false);
    else if (v.first_bad_id) setReviewMsg(`Audit log BROKEN at entry #${v.first_bad_id}. Do not rely on it. See RUNBOOK.`, true);
    else setReviewMsg(v.detail || "Could not verify the audit log.", true);
  } catch {
    setReviewMsg("Could not reach the backend.", true);
  }
}

function updateProgress() {
  const total = items.length;
  const done = items.filter(it => !undecided(it)).length;
  $("toggle-rail").textContent = `Findings · ${done}/${total}`;
  $("open-rail").textContent = `» Findings · ${done}/${total}`;  // progress stays visible with the rail closed
  $("progress-bar").style.width = total ? `${(100 * done) / total}%` : "100%";
  $("review-progress").textContent = review.signedOff ? `Signed off · ${done} of ${total} decided`
    : done < total ? `${done} of ${total} decided · ${total - done} left` : `All ${total} decided · ready to sign off`;
  $("signoff-btn").disabled = review.signedOff || done < total || !review.id;
  $("signoff-btn").title = done < total ? `${total - done} finding(s) still need a decision` : "";
  $("next-undecided").classList.toggle("hidden", review.signedOff || done === total);
}

function setReviewMsg(text, isError) {
  const el = $("review-msg");
  el.textContent = text;
  el.className = `notice ${isError ? "error" : "ok"}${text ? "" : " hidden"}`;
}

// ── one click handler for the whole page ──────────────────────────────────────────────────────
document.addEventListener("click", e => {
  const t = e.target.closest("[data-act]");
  if (!t) return;
  const { act, id } = t.dataset;
  if (act !== "select-clause") e.stopPropagation();
  if (act === "filter") { filter = t.dataset.filter; renderFilters(); renderRail(); }
  else if (act === "select-finding") select({ kind: "finding", id });
  else if (act === "select-clause") select({ kind: "clause", index: Number(t.dataset.index) });
  else if (act === "expand-run") { expandedRuns.add(Number(t.dataset.start)); renderClauses(); }
  else if (act === "view") viewIn(t.dataset.kind, t.dataset.key);
  else if (act === "decide") decide(id, t.dataset.decision);
  else if (act === "edit-open") { if (!reviewerName()) return; editing = id; showTab("detail"); renderDetail(); $("edit-text")?.focus(); }
  else if (act === "edit-cancel") { editing = null; renderDetail(); }
  else if (act === "edit-save") {
    const text = $("edit-text").value.trim();
    if (!text) return setReviewMsg("Type your wording before saving an edit.", true);
    decide(id, "edit", text);
  }
  else if (act === "next") jumpToUndecided();
});

// ── tooltip (any element with data-tip) ───────────────────────────────────────────────────────
const tip = $("global-tooltip");
document.addEventListener("mouseover", e => {
  const el = e.target.closest("[data-tip]");
  if (!el || !el.dataset.tip) return tip.classList.add("hidden");
  const r = el.getBoundingClientRect();
  tip.textContent = el.dataset.tip;
  tip.classList.remove("hidden");
  tip.style.left = `${Math.max(8, Math.min(window.innerWidth - 288, r.left + r.width / 2 - 140))}px`;
  tip.style.top = `${Math.max(8, r.top - tip.offsetHeight - 8)}px`;
});

// ── helpers ───────────────────────────────────────────────────────────────────────────────────
function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function setLoading(on) {
  $("loading").classList.toggle("hidden", !on);
  $("analyze-btn").disabled = on;
}
function showError(msg) { $("error-msg").textContent = msg; $("error-msg").classList.remove("hidden"); }
function hideError() { $("error-msg").classList.add("hidden"); }

function resetUI() {
  selectedFile = null; docFile = null; lastData = null; items = []; selected = null;
  showTab("detail");
  fileInput.value = "";
  $("drop-label").textContent = "Drop a file here, or click to browse";
  $("analyze-btn").disabled = true;
  $("workspace").classList.add("hidden");
  $("upload-view").classList.remove("hidden");
  $("new-review").classList.add("hidden");
  $("pane-toggles").classList.add("hidden");
  setPane("rail", true); setPane("detail", true);
  $("topbar-doc").textContent = "";
  hideError();
  window.scrollTo({ top: 0 });
}
