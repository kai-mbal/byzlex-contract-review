"""
Day 1 smoke test [Python]
What: Open a PDF file and print the first 500 characters of extracted text.
Why: Prove our environment and pypdf work end-to-end before building anything on top.
How it fits: This is throwaway. The real extraction logic lives in backend/app/services/ later.

Usage:
    python backend/scripts/01_extract_pdf.py path/to/some.pdf
"""
import sys
from pypdf import PdfReader


def main():
    if len(sys.argv) < 2:
        print("Usage: python 01_extract_pdf.py <path-to-pdf>")
        sys.exit(1)

    pdf_path = sys.argv[1]
    reader = PdfReader(pdf_path)

    print(f"Pages: {len(reader.pages)}")

    text = ""
    for page in reader.pages:
        text += page.extract_text()

    print("--- first 500 characters ---")
    print(text[:500])


if __name__ == "__main__":
    main()
