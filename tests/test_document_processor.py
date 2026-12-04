
from pathlib import Path

import pytest
from docx import Document
from reportlab.pdfgen import canvas

from backend.src.knowledge.document_processor import (
    DocumentValidationError,
    DocumentProcessingError,
    calculate_sha256,
    process_document,
    validate_document,
)


def create_sample_docx(path: Path):
    document = Document()
    document.add_paragraph("ScrapeScout Knowledge Base Test")
    document.save(path)


def create_sample_pdf(path: Path):
    pdf = canvas.Canvas(str(path))
    pdf.drawString(100, 750, "ScrapeScout Knowledge Base PDF Test")
    pdf.save()


def test_reject_unsupported_file():
    with pytest.raises(DocumentValidationError):
        validate_document("test.txt", b"sample content")


def test_reject_empty_file():
    with pytest.raises(DocumentValidationError):
        validate_document("test.pdf", b"")


def test_reject_fake_pdf():
    with pytest.raises(DocumentValidationError):
        validate_document("test.pdf", b"This is not a PDF")


def test_reject_extension_mismatch():
    with pytest.raises(DocumentValidationError):
        validate_document("test.docx", b"%PDF-1.4 fake PDF")


def test_reject_oversized_file():
    with pytest.raises(DocumentValidationError):
        validate_document(
            "test.pdf",
            b"%PDF-1.4 sample content",
            max_file_size=5,
        )


def test_calculate_sha256():
    import hashlib

    data = b"ScrapeScout"

    assert calculate_sha256(data) == hashlib.sha256(data).hexdigest()


def test_extract_docx_text(tmp_path):
    file_path = tmp_path / "sample.docx"
    create_sample_docx(file_path)

    result = process_document(
        file_path.name,
        file_path.read_bytes(),
    )

    assert result.extracted_text == "ScrapeScout Knowledge Base Test"
    assert result.content_type.endswith("wordprocessingml.document")
    assert result.file_size_bytes > 0
    assert len(result.sha256) == 64


def test_extract_pdf_text(tmp_path):
    file_path = tmp_path / "sample.pdf"
    create_sample_pdf(file_path)

    result = process_document(
        file_path.name,
        file_path.read_bytes(),
    )

    assert "ScrapeScout Knowledge Base PDF Test" in result.extracted_text
    assert result.content_type == "application/pdf"
    assert result.file_size_bytes > 0
    assert len(result.sha256) == 64
