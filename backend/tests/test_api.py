"""
Proves the upload boundary rejects what it should before any text reaches Claude:
spoofed file types (L-05), oversized files (L-06), and calls from other websites (L-09).
No Claude calls are made. Every request here is refused first.
"""

from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.routes.analyze import MAX_BYTES

client = TestClient(app)
PDF = "application/pdf"


def test_text_file_claiming_to_be_a_pdf_is_refused():
    r = client.post("/analyze", files={"file": ("contract.pdf", b"just some text", PDF)})
    assert r.status_code == 415


def test_oversized_upload_is_refused():
    r = client.post("/analyze", files={"file": ("big.pdf", b"%PDF-" + b"0" * MAX_BYTES, PDF)})
    assert r.status_code == 413


def test_unsupported_type_is_refused():
    r = client.post("/analyze", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 415


def test_cors_allows_the_local_page_and_refuses_other_sites():
    local = client.options("/analyze", headers={"Origin": "null", "Access-Control-Request-Method": "POST"})
    other = client.options("/analyze", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert local.headers.get("access-control-allow-origin") == "null"
    assert "access-control-allow-origin" not in other.headers
