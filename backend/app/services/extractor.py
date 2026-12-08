# extractor.py [Python]
# What: Extract plain text from uploaded PDF and DOCX files.
# Why: Everything downstream (Claude calls, date verification) needs clean text.
# How it fits: Called by routes/analyze.py before the Claude service runs.

import sys
from pypdf import PdfReader
from docx import Document


def extract_text(file_path: str, content_type: str) -> str:
    """
    Route the file to the right extractor based on its type,
    and return all text as a single string.
    """
    if content_type == "application/pdf":
        return _extract_pdf(file_path)
    elif content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        return _extract_docx(file_path)
    else:
        raise ValueError(
            f"Unsupported file type '{content_type}'. Only PDF and DOCX are accepted."
        )


def _extract_pdf(file_path: str) -> str:
    """Open a PDF, loop every page, collect text, return it joined."""
    reader = PdfReader(file_path)
    pages = []
    for page in reader.pages:
        text = page.extract_text()
        if text:
            pages.append(text)
    return "\n".join(pages)


def _extract_docx(file_path: str) -> str:
    """Open a DOCX, loop every paragraph, skip blanks, return joined."""
    doc = Document(file_path)
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
    return "\n".join(paragraphs)


# ─── local test harness ───────────────────────────────────────────────────────
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python extractor.py <path-to-file.pdf|.docx>")
        sys.exit(1)

    path = sys.argv[1]
    if path.endswith(".pdf"):
        ct = "application/pdf"
    elif path.endswith(".docx"):
        ct = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        print("Provide a .pdf or .docx file.")
        sys.exit(1)

    result = extract_text(path, ct)
    print(f"Extracted {len(result)} characters")
    print("--- first 500 ---")
    print(result[:500])
