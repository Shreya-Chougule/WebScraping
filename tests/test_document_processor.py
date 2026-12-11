
from io import BytesIO
from pathlib import Path
import zipfile

import pytest
from docx import Document
from reportlab.pdfgen import canvas

from backend.src.knowledge.document_processor import (
    DEFAULT_MAX_DOCX_TEXT_BYTES,
    DEFAULT_MAX_EXTRACTED_TEXT_BYTES,
    DEFAULT_MAX_FILE_SIZE,
    DEFAULT_MAX_PDF_PAGES,
    MAX_CONFIGURED_FILE_SIZE,
    DEFAULT_PROCESSING_TIMEOUT_SECONDS,
    DocumentValidationError,
    DocumentProcessingError,
    calculate_sha256,
    detect_file_type,
    get_max_docx_text_bytes,
    get_max_extracted_text_bytes,
    get_max_file_size,
    get_max_pdf_pages,
    get_processing_timeout_seconds,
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


def make_pdf_bytes(text: str = "Test PDF", pages: int = 1) -> bytes:
    output = BytesIO()
    pdf = canvas.Canvas(output)
    for page_number in range(pages):
        pdf.drawString(72, 720, f"{text} {page_number}")
        if page_number < pages - 1:
            pdf.showPage()
    pdf.save()
    return output.getvalue()


def make_docx_bytes(text: str) -> bytes:
    output = BytesIO()
    document = Document()
    document.add_paragraph(text)
    document.save(output)
    return output.getvalue()


def make_docx_zip(contents: dict[str, bytes]) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in contents.items():
            archive.writestr(name, value)
    return output.getvalue()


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


def test_resource_limit_defaults_are_conservative():
    assert get_max_file_size() == DEFAULT_MAX_FILE_SIZE == 10 * 1024 * 1024
    assert get_max_pdf_pages() == DEFAULT_MAX_PDF_PAGES == 100
    assert get_max_extracted_text_bytes() == DEFAULT_MAX_EXTRACTED_TEXT_BYTES
    assert get_max_docx_text_bytes() == DEFAULT_MAX_DOCX_TEXT_BYTES
    assert get_processing_timeout_seconds() == DEFAULT_PROCESSING_TIMEOUT_SECONDS


@pytest.mark.parametrize("configured_size", ["0", "-1", "10485761", "invalid"])
def test_document_size_configuration_rejects_unsafe_limits(
    monkeypatch,
    configured_size,
):
    monkeypatch.setenv("KNOWLEDGE_MAX_FILE_SIZE_BYTES", configured_size)
    with pytest.raises(DocumentValidationError):
        get_max_file_size()


def test_document_size_configuration_accepts_storage_boundary(monkeypatch):
    monkeypatch.setenv(
        "KNOWLEDGE_MAX_FILE_SIZE_BYTES",
        str(MAX_CONFIGURED_FILE_SIZE),
    )
    assert get_max_file_size() == MAX_CONFIGURED_FILE_SIZE


def test_pdf_page_count_limit_rejects_before_storage_validation_completes(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_MAX_PDF_PAGES", "1")

    with pytest.raises(DocumentValidationError, match="page count"):
        validate_document("two-pages.pdf", make_pdf_bytes(pages=2))

    assert validate_document("one-page.pdf", make_pdf_bytes(pages=1)) == "application/pdf"


def test_pdf_extracted_text_limit_rejects_without_truncating(monkeypatch):
    payload = make_pdf_bytes("BOUNDARYTEXT")
    monkeypatch.setenv("KNOWLEDGE_MAX_EXTRACTED_TEXT_BYTES", "100")
    exact = process_document("bounded.pdf", payload)
    monkeypatch.setenv(
        "KNOWLEDGE_MAX_EXTRACTED_TEXT_BYTES",
        str(len(exact.extracted_text.encode("utf-8")) - 1),
    )

    with pytest.raises(DocumentValidationError, match="maximum allowed size"):
        process_document("oversized-text.pdf", payload)


def test_docx_extracted_text_limit_rejects_without_truncating(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_MAX_DOCX_TEXT_BYTES", "12")

    with pytest.raises(DocumentValidationError, match="maximum allowed size"):
        process_document("oversized-text.docx", make_docx_bytes("x" * 13))

    monkeypatch.setenv("KNOWLEDGE_MAX_DOCX_TEXT_BYTES", "13")
    result = process_document("boundary.docx", make_docx_bytes("x" * 13))
    assert result.extracted_text == "x" * 13


def test_docx_uncompressed_size_and_entry_limits_reject_suspicious_archives(monkeypatch):
    archive = make_docx_zip({
        "[Content_Types].xml": b"x" * 80,
        "word/document.xml": b"y" * 80,
    })
    monkeypatch.setenv("KNOWLEDGE_MAX_DOCX_UNCOMPRESSED_BYTES", "100")
    with pytest.raises(DocumentValidationError, match="extraction size"):
        detect_file_type(archive)

    monkeypatch.setenv("KNOWLEDGE_MAX_DOCX_UNCOMPRESSED_BYTES", "1000")
    monkeypatch.setenv("KNOWLEDGE_MAX_DOCX_ENTRIES", "1")
    with pytest.raises(DocumentValidationError, match="too many"):
        detect_file_type(archive)


def test_malformed_docx_xml_is_rejected_as_validation_error():
    malformed_docx = make_docx_zip({
        "[Content_Types].xml": b"<Types></Types>",
        "word/document.xml": b"<not-closed>",
    })

    with pytest.raises(DocumentValidationError, match="valid DOCX"):
        validate_document("malformed.docx", malformed_docx)


def test_pdf_validation_timeout_terminates_worker(monkeypatch):
    monkeypatch.setenv("KNOWLEDGE_PROCESSING_TIMEOUT_SECONDS", "0.001")

    with pytest.raises(DocumentValidationError, match="maximum processing time"):
        validate_document("timeout.pdf", make_pdf_bytes())


@pytest.mark.parametrize(
    "setting,value",
    [
        ("KNOWLEDGE_MAX_PDF_PAGES", "0"),
        ("KNOWLEDGE_MAX_EXTRACTED_TEXT_BYTES", "10485761"),
        ("KNOWLEDGE_PROCESSING_TIMEOUT_SECONDS", "121"),
    ],
)
def test_invalid_or_unsafe_resource_limit_configuration_is_rejected(
    monkeypatch,
    setting,
    value,
):
    monkeypatch.setenv(setting, value)
    with pytest.raises(DocumentValidationError):
        if setting == "KNOWLEDGE_MAX_PDF_PAGES":
            get_max_pdf_pages()
        elif setting == "KNOWLEDGE_MAX_EXTRACTED_TEXT_BYTES":
            get_max_extracted_text_bytes()
        else:
            get_processing_timeout_seconds()
