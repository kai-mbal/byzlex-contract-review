# segmenter.py [Python]
# What: Splits a contract's extracted text into clauses (pipeline step 2).
# Why: Every later step (clause type, market comparison, playbook, risk rules) works on one
#      clause at a time. Each clause keeps its exact character offsets in the source text,
#      so anything shown to an attorney can be traced back to where it sits in the document.
# How it fits: Called by routes/analyze.py after extractor.py. Its Clause objects feed the
#      classifier and retrieval. Rule-based by design (ARCHITECTURE.md §7), with no model to train.

import re
from dataclasses import dataclass

# A section number that starts a new clause:
#   "ARTICLE IV" / "Section 5" / "1." / "2.3" / "4.1.2"  ... followed by a space and a
#   capital letter, quote, or "(". "2.5 million" and "1.5 times" do not qualify.
_SECTION = re.compile(
    r"(?:(?:ARTICLE|Article|SECTION|Section)\s+[IVXLC\d]+[A-Za-z.]*"
    r"|\d{1,2}(?:\.\d{1,2}){1,3}\.?"
    r"|\d{1,2}\.)"
    r"(?=\s+[\"“(A-Z])"
)

# Words that, right before a number, mean it is a cross-reference ("under Section 2.3",
# "and 4.1"), not the start of a new clause.
_REFERENCE_WORDS = {
    "section", "sections", "article", "articles", "paragraph", "paragraphs", "clause",
    "clauses", "and", "or", "to", "of", "in", "under", "see", "per", "through", "exhibit",
    "schedule", "subsection", "§",
}

MIN_WORDS = 6      # shorter segments are headings ("2. DEFINITIONS"), merged into the next
MAX_WORDS = 220    # longer ones are split at sentence ends. CUAD spans: median 31, p99 200


@dataclass(frozen=True)
class Clause:
    index: int
    text: str
    char_start: int   # source_text[char_start:char_end] == text, always
    char_end: int

    @property
    def word_count(self) -> int:
        return len(self.text.split())


def _is_boundary(text: str, start: int) -> bool:
    """A number starts a clause only if it opens the text, a line, or a new sentence."""
    before = text[:start].rstrip(" \t")
    if not before or before.endswith("\n"):
        return True
    previous_word = before.split()[-1].lower().strip("(,")
    if previous_word in _REFERENCE_WORDS:
        return False
    # Inline numbering (common in CUAD and in PDFs that lost their line breaks) follows
    # the end of a sentence, a heading, or a colon.
    return before[-1] in ".;:)”\"" or before[-1].isupper()


def _split_long(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Cut an over-long span at sentence ends into pieces of at most ~MAX_WORDS words."""
    pieces, piece_start, words = [], start, 0
    for match in re.finditer(r"[^.;]+[.;]+\s*|[^.;]+$", text[start:end]):
        words += len(match.group().split())
        if words >= MAX_WORDS:
            piece_end = start + match.end()
            pieces.append((piece_start, piece_end))
            piece_start, words = piece_end, 0
    if piece_start < end:
        pieces.append((piece_start, end))
    return pieces


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    """Move offsets inward past surrounding whitespace, so the slice has none."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def segment(text: str) -> list[Clause]:
    """
    Split contract text into clauses with exact character offsets.

    Example:
        segment('The parties agree: 1. BACKGROUND 1.1 JHU owns the invention described. '
                '1.2 Company wishes to license it on the terms below.')
        -> [Clause(0, 'The parties agree: 1. BACKGROUND 1.1 JHU owns the invention described.', 0, 70),
            Clause(1, '1.2 Company wishes to license it on the terms below.', 71, 123)]
        "1. BACKGROUND" alone is a heading, so it stays attached rather than becoming a clause.
    """
    starts = [0] + [m.start() for m in _SECTION.finditer(text) if m.start() and _is_boundary(text, m.start())]
    spans = [_trim(text, s, e) for s, e in zip(starts, starts[1:] + [len(text)])]
    spans = [(s, e) for s, e in spans if e > s]

    # Paragraph fallback: a contract with no section numbering is split on blank lines.
    if len(starts) == 1:
        breaks = [0] + [m.end() for m in re.finditer(r"\n\s*\n", text)]
        spans = [_trim(text, s, e) for s, e in zip(breaks, breaks[1:] + [len(text)])]
        spans = [(s, e) for s, e in spans if e > s]

    # Merge headings and fragments forward into the clause they introduce.
    merged: list[tuple[int, int]] = []
    pending_start = None
    for s, e in spans:
        if pending_start is not None:
            s = pending_start
        if len(text[s:e].split()) < MIN_WORDS:
            pending_start = s
            continue
        merged.append((s, e))
        pending_start = None
    if pending_start is not None:
        if merged:
            merged[-1] = (merged[-1][0], spans[-1][1])
        else:
            merged.append((pending_start, spans[-1][1]))

    final = []
    for s, e in merged:
        for ps, pe in _split_long(text, s, e) if len(text[s:e].split()) > MAX_WORDS else [(s, e)]:
            ps, pe = _trim(text, ps, pe)
            if pe > ps:
                final.append((ps, pe))

    return [Clause(i, text[s:e], s, e) for i, (s, e) in enumerate(final)]
