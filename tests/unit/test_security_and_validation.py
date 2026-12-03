from __future__ import annotations

from pathlib import Path
import pytest

from backend.app.core.security import (
    SecurityError,
    create_access_token,
    decode_access_token,
    hash_password,
    safe_resolve_within,
    sanitize_path_segment,
    validate_url,
    verify_password,
)
from backend.app.services.file_validator import validate_downloaded_file
from tests.fixtures.mock_repositories import PDF_THESIS_2018


def test_ssrf_and_url_validation_blocks_private_and_bad_schemes():
    for bad in [
        "file:///etc/passwd",
        "ftp://example.edu/paper.pdf",
        "http://127.0.0.1:8000/secret",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://user:pass@repository.edu/",
    ]:
        with pytest.raises(SecurityError):
            validate_url(bad, allow_private=False, resolve_dns=False)

    assert validate_url("https://erepository.uonbi.ac.ke/", allow_private=False, resolve_dns=False) == "https://erepository.uonbi.ac.ke/"


def test_path_traversal_and_reserved_names():
    base = Path("/tmp/arh_test_base").resolve()
    with pytest.raises(SecurityError):
        safe_resolve_within(base, "..", "etc", "passwd")
    assert sanitize_path_segment("CON") == "CON_item"
    assert sanitize_path_segment("../../evil/file") == "evil_file"


def test_file_validator_catches_html_error_page_masquerading_as_pdf(tmp_path: Path):
    fake_pdf = tmp_path / "thesis.pdf"
    fake_pdf.write_bytes(b"<!DOCTYPE html><html><head><title>404 Not Found</title></head><body>Error</body></html>")
    res = validate_downloaded_file(fake_pdf, expected_format="pdf", allowed_formats=["pdf"])
    assert res.is_valid is False
    assert res.validation_status == "invalid_html_error"

    real_pdf = tmp_path / "valid.pdf"
    real_pdf.write_bytes(PDF_THESIS_2018)
    res_ok = validate_downloaded_file(real_pdf, expected_format="pdf", allowed_formats=["pdf"])
    assert res_ok.is_valid is True
    assert res_ok.detected_format == "pdf"
    assert len(res_ok.sha256_checksum) == 64


def test_password_hashing_and_jwt_tokens():
    h = hash_password("StrongResearchPass123!")
    assert verify_password("StrongResearchPass123!", h) is True
    assert verify_password("WrongPass!", h) is False

    token = create_access_token("42", "admin", {"email": "admin@uni.edu"})
    decoded = decode_access_token(token)
    assert decoded["sub"] == "42"
    assert decoded["role"] == "admin"
