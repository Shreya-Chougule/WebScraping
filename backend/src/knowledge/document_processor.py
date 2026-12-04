
import hashlib
import io
import os
import zipfile
from dataclasses import dataclass
from pathlib import PurePath


DEFAULT_MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB

PDF_CONTENT_TYPE = "application/pdf"

DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument."
    "wordprocessingml.document"
)

DOCX_REQUIRED_FILES = {
    "[Content_Types].xml",
    "word/document.xml",
}


class DocumentValidationError(ValueError):
    """Raised when an uploaded document is invalid."""


class DocumentProcessingError(RuntimeError):
    """Raised when document text extraction fails."""


@dataclass(frozen=True)
class ProcessedDocument:
    filename: str
    content_type: str
    file_size_bytes: int
    sha256: str
    extracted_text: str


def get_max_file_size() -> int:
    """Read the configurable document size limit."""

    configured_size = os.getenv("KNOWLEDGE_MAX_FILE_SIZE_BYTES")

    if not configured_size:
        return DEFAULT_MAX_FILE_SIZE

    try:
        max_size = int(configured_size)
    except ValueError as exc:
        raise DocumentValidationError(
            "Invalid document size configuration."
        ) from exc

    if max_size <= 0:
        raise DocumentValidationError(
            "Document size limit must be positive."
        )

    return max_size


def validate_filename(filename: str) -> str:
    """Accept only PDF and DOCX filenames."""

    if not isinstance(filename, str) or not filename.strip():
        raise DocumentValidationError("Filename is required.")

    if "\x00" in filename:
        raise DocumentValidationError("Invalid filename.")

    safe_name = PurePath(filename.replace("\\", "/")).name

    if safe_name != filename or safe_name in ("", ".", ".."):
        raise DocumentValidationError("Invalid filename.")

    extension = PurePath(safe_name).suffix.casefold()

    if extension not in (".pdf", ".docx"):
        raise DocumentValidationError(
            "Only PDF and DOCX files are supported."
        )

    return extension


def detect_file_type(file_bytes: bytes) -> str:
    """Detect the actual file type from its contents."""

    if not isinstance(file_bytes, bytes) or not file_bytes:
        raise DocumentValidationError("File is empty or invalid.")

    if file_bytes.startswith(b"%PDF-"):
        return PDF_CONTENT_TYPE

    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as archive:
            names = set(archive.namelist())

            if not DOCX_REQUIRED_FILES.issubset(names):
                raise DocumentValidationError(
                    "File is not a valid DOCX document."
                )

            if len(names) > 10000:
                raise DocumentValidationError(
                    "DOCX contains too many internal files."
                )

            total_uncompressed = sum(
                item.file_size for item in archive.infolist()
            )

            if total_uncompressed > 50 * 1024 * 1024:
                raise DocumentValidationError(
                    "DOCX contents exceed the allowed extraction size."
                )

            for item in archive.infolist():
                if item.flag_bits & 0x1:
                    raise DocumentValidationError(
                        "Encrypted DOCX files are not supported."
                    )

        return DOCX_CONTENT_TYPE

    except zipfile.BadZipFile:
        raise DocumentValidationError(
            "File content is not a valid PDF or DOCX document."
        )


def validate_document(
    filename: str,
    file_bytes: bytes,
    max_file_size: int | None = None,
) -> str:
    """Validate filename, size and actual document content."""

    extension = validate_filename(filename)

    if not isinstance(file_bytes, bytes) or not file_bytes:
        raise DocumentValidationError("File is empty or invalid.")

    size_limit = (
        max_file_size
        if max_file_size is not None
        else get_max_file_size()
    )

    if not isinstance(size_limit, int) or size_limit <= 0:
        raise DocumentValidationError(
            "Document size limit must be positive."
        )

    if len(file_bytes) > size_limit:
        raise DocumentValidationError(
            "Document exceeds the maximum allowed file size."
        )

    actual_type = detect_file_type(file_bytes)

    if extension == ".pdf" and actual_type != PDF_CONTENT_TYPE:
        raise DocumentValidationError(
            "File extension does not match its actual content."
        )

    if extension == ".docx" and actual_type != DOCX_CONTENT_TYPE:
        raise DocumentValidationError(
            "File extension does not match its actual content."
        )

    return actual_type


def calculate_sha256(file_bytes: bytes) -> str:
    """Calculate the SHA-256 hash of a document."""

    return hashlib.sha256(file_bytes).hexdigest()


def extract_pdf_text(file_bytes: bytes) -> str:
    """Extract text from a PDF document."""

    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(file_bytes))

        if reader.is_encrypted:
            raise DocumentProcessingError(
                "Encrypted PDF files are not supported."
            )

        extracted_pages = []

        for page in reader.pages:
            extracted_pages.append(page.extract_text() or "")

        return "\n".join(extracted_pages).strip()

    except DocumentProcessingError:
        raise
    except ImportError as exc:
        raise DocumentProcessingError(
            "PDF extraction requires the pypdf package."
        ) from exc
    except Exception as exc:
        raise DocumentProcessingError(
            "Could not extract text from the PDF."
        ) from exc


def extract_docx_text(file_bytes: bytes) -> str:
    """Extract paragraphs and table text from a DOCX document."""

    try:
        from docx import Document

        document = Document(io.BytesIO(file_bytes))

        parts = []

        for paragraph in document.paragraphs:
            if paragraph.text.strip():
                parts.append(paragraph.text)

        for table in document.tables:
            for row in table.rows:
                values = [
                    cell.text.strip() for cell in row.cells
                ]
                parts.append(" | ".join(values))

        return "\n".join(parts).strip()

    except ImportError as exc:
        raise DocumentProcessingError(
            "DOCX extraction requires the python-docx package."
        ) from exc
    except Exception as exc:
        raise DocumentProcessingError(
            "Could not extract text from the DOCX."
        ) from exc


def process_document(
    filename: str,
    file_bytes: bytes,
    max_file_size: int | None = None,
) -> ProcessedDocument:
    """Validate a document, extract text and calculate its hash."""

    content_type = validate_document(
        filename,
        file_bytes,
        max_file_size=max_file_size,
    )

    if content_type == PDF_CONTENT_TYPE:
        extracted_text = extract_pdf_text(file_bytes)
    else:
        extracted_text = extract_docx_text(file_bytes)

    if not extracted_text:
        raise DocumentProcessingError(
            "No extractable text was found in the document."
        )

    return ProcessedDocument(
        filename=filename,
        content_type=content_type,
        file_size_bytes=len(file_bytes),
        sha256=calculate_sha256(file_bytes),
        extracted_text=extracted_text,
    )
