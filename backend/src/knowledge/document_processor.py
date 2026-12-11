
import hashlib
import io
import multiprocessing
import math
import os
import zipfile
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any


DEFAULT_MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
DEFAULT_MAX_PDF_PAGES = 100
DEFAULT_MAX_EXTRACTED_TEXT_BYTES = 1 * 1024 * 1024
DEFAULT_MAX_DOCX_TEXT_BYTES = 1 * 1024 * 1024
DEFAULT_MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_DOCX_ENTRIES = 10000
DEFAULT_PROCESSING_TIMEOUT_SECONDS = 10.0
MAX_CONFIGURED_FILE_SIZE = 10 * 1024 * 1024
MAX_PDF_DECODED_STREAM_BYTES = 16 * 1024 * 1024
MAX_PDF_STREAM_DECODING_WORK_BYTES = 64 * 1024 * 1024

MAX_CONFIGURED_PDF_PAGES = 1000
MAX_CONFIGURED_EXTRACTED_TEXT_BYTES = 10 * 1024 * 1024
MAX_CONFIGURED_DOCX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_CONFIGURED_DOCX_ENTRIES = 25000
MAX_CONFIGURED_PROCESSING_TIMEOUT_SECONDS = 120.0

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


class DocumentProcessingTimeoutError(DocumentProcessingError):
    """Raised when a document parser exceeds its configured time limit."""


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

    if max_size <= 0 or max_size > MAX_CONFIGURED_FILE_SIZE:
        raise DocumentValidationError(
            f"Document size limit must be between 1 and {MAX_CONFIGURED_FILE_SIZE} bytes."
        )

    return max_size


def _get_positive_integer_setting(
    setting_name: str,
    default: int,
    maximum: int,
) -> int:
    configured_value = os.getenv(setting_name)
    if not configured_value:
        return default

    try:
        value = int(configured_value)
    except ValueError as exc:
        raise DocumentValidationError(
            f"Invalid {setting_name} configuration."
        ) from exc

    if value <= 0 or value > maximum:
        raise DocumentValidationError(
            f"{setting_name} must be between 1 and {maximum}."
        )
    return value


def get_max_pdf_pages() -> int:
    return _get_positive_integer_setting(
        "KNOWLEDGE_MAX_PDF_PAGES",
        DEFAULT_MAX_PDF_PAGES,
        MAX_CONFIGURED_PDF_PAGES,
    )


def get_max_extracted_text_bytes() -> int:
    return _get_positive_integer_setting(
        "KNOWLEDGE_MAX_EXTRACTED_TEXT_BYTES",
        DEFAULT_MAX_EXTRACTED_TEXT_BYTES,
        MAX_CONFIGURED_EXTRACTED_TEXT_BYTES,
    )


def get_max_docx_text_bytes() -> int:
    return _get_positive_integer_setting(
        "KNOWLEDGE_MAX_DOCX_TEXT_BYTES",
        DEFAULT_MAX_DOCX_TEXT_BYTES,
        MAX_CONFIGURED_EXTRACTED_TEXT_BYTES,
    )


def get_max_docx_uncompressed_bytes() -> int:
    return _get_positive_integer_setting(
        "KNOWLEDGE_MAX_DOCX_UNCOMPRESSED_BYTES",
        DEFAULT_MAX_DOCX_UNCOMPRESSED_BYTES,
        MAX_CONFIGURED_DOCX_UNCOMPRESSED_BYTES,
    )


def get_max_docx_entries() -> int:
    return _get_positive_integer_setting(
        "KNOWLEDGE_MAX_DOCX_ENTRIES",
        DEFAULT_MAX_DOCX_ENTRIES,
        MAX_CONFIGURED_DOCX_ENTRIES,
    )


def get_processing_timeout_seconds() -> float:
    configured_value = os.getenv("KNOWLEDGE_PROCESSING_TIMEOUT_SECONDS")
    if not configured_value:
        return DEFAULT_PROCESSING_TIMEOUT_SECONDS

    try:
        timeout = float(configured_value)
    except ValueError as exc:
        raise DocumentValidationError(
            "Invalid KNOWLEDGE_PROCESSING_TIMEOUT_SECONDS configuration."
        ) from exc

    if (
        not math.isfinite(timeout)
        or timeout <= 0
        or timeout > MAX_CONFIGURED_PROCESSING_TIMEOUT_SECONDS
    ):
        raise DocumentValidationError(
            "KNOWLEDGE_PROCESSING_TIMEOUT_SECONDS must be greater than zero "
            "and no more than 120."
        )
    return timeout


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
            entries = archive.infolist()
            names = [item.filename for item in entries]

            if len(entries) > get_max_docx_entries():
                raise DocumentValidationError(
                    "DOCX contains too many internal files."
                )

            if len(set(names)) != len(names):
                raise DocumentValidationError(
                    "DOCX contains duplicate internal files."
                )

            if not DOCX_REQUIRED_FILES.issubset(set(names)):
                raise DocumentValidationError(
                    "File is not a valid DOCX document."
                )

            total_uncompressed = 0
            max_uncompressed_bytes = get_max_docx_uncompressed_bytes()
            for item in entries:
                if item.flag_bits & 0x1:
                    raise DocumentValidationError(
                        "Encrypted DOCX files are not supported."
                    )
                if (
                    item.filename.startswith(("/", "\\"))
                    or "\\" in item.filename
                    or ".." in item.filename.split("/")
                ):
                    raise DocumentValidationError(
                        "DOCX contains an unsafe internal path."
                    )
                total_uncompressed += item.file_size
                if total_uncompressed > max_uncompressed_bytes:
                    raise DocumentValidationError(
                        "DOCX contents exceed the allowed extraction size."
                    )

        return DOCX_CONTENT_TYPE

    except (zipfile.BadZipFile, OSError, EOFError):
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

    try:
        if actual_type == PDF_CONTENT_TYPE:
            _run_document_worker("inspect_pdf", file_bytes)
        else:
            _run_document_worker("inspect_docx", file_bytes)
    except DocumentProcessingTimeoutError as exc:
        raise DocumentValidationError(
            "Document validation exceeded the maximum processing time."
        ) from exc
    except DocumentProcessingError as exc:
        raise DocumentValidationError(
            "File content is not a valid document."
        ) from exc

    return actual_type


def calculate_sha256(file_bytes: bytes) -> str:
    """Calculate the SHA-256 hash of a document."""

    return hashlib.sha256(file_bytes).hexdigest()


def _inspect_pdf(file_bytes: bytes) -> int:
    try:
        from pypdf import PdfReader, apply_configuration
    except ImportError as exc:
        raise DocumentProcessingError(
            "PDF extraction requires the pypdf package."
        ) from exc

    try:
        with apply_configuration(
            maximum_declared_stream_length=MAX_PDF_DECODED_STREAM_BYTES,
            array_based_stream_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
            jbig2_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
            lzw_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
            run_length_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
            zlib_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
            brotli_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
            stream_decoding_work_maximum_length=MAX_PDF_STREAM_DECODING_WORK_BYTES,
            image_maximum_buffer_size=MAX_PDF_DECODED_STREAM_BYTES,
            page_tree_maximum_entries=MAX_CONFIGURED_PDF_PAGES * 2,
        ):
            reader = PdfReader(io.BytesIO(file_bytes))
            if reader.is_encrypted:
                raise DocumentValidationError(
                    "Encrypted PDF files are not supported."
                )
            page_count = len(reader.pages)
    except DocumentValidationError:
        raise
    except Exception as exc:
        raise DocumentValidationError(
            "File content is not a valid PDF document."
        ) from exc

    if page_count > get_max_pdf_pages():
        raise DocumentValidationError(
            "PDF exceeds the maximum allowed page count."
        )
    return page_count


def _append_bounded_text(
    parts: list[str],
    text: str,
    current_size: int,
    max_size: int,
) -> int:
    separator_size = 1 if parts else 0
    next_size = current_size + separator_size + len(text.encode("utf-8"))
    if next_size > max_size:
        raise DocumentValidationError(
            "Extracted text exceeds the maximum allowed size."
        )
    parts.append(text)
    return next_size


def _extract_pdf_text(file_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader, apply_configuration
    except ImportError as exc:
        raise DocumentProcessingError(
            "PDF extraction requires the pypdf package."
        ) from exc

    _inspect_pdf(file_bytes)
    parts: list[str] = []
    current_size = 0
    max_text_size = get_max_extracted_text_bytes()

    with apply_configuration(
        maximum_declared_stream_length=MAX_PDF_DECODED_STREAM_BYTES,
        array_based_stream_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
        jbig2_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
        lzw_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
        run_length_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
        zlib_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
        brotli_maximum_output_length=MAX_PDF_DECODED_STREAM_BYTES,
        stream_decoding_work_maximum_length=MAX_PDF_STREAM_DECODING_WORK_BYTES,
        image_maximum_buffer_size=MAX_PDF_DECODED_STREAM_BYTES,
        page_tree_maximum_entries=MAX_CONFIGURED_PDF_PAGES * 2,
    ):
        reader = PdfReader(io.BytesIO(file_bytes))
        for page in reader.pages:
            page_text = page.extract_text() or ""
            current_size = _append_bounded_text(
                parts,
                page_text,
                current_size,
                max_text_size,
            )

    return "\n".join(parts).strip()


def _inspect_docx(file_bytes: bytes) -> None:
    try:
        from docx import Document
    except ImportError as exc:
        raise DocumentProcessingError(
            "DOCX extraction requires the python-docx package."
        ) from exc

    try:
        Document(io.BytesIO(file_bytes))
    except Exception as exc:
        raise DocumentValidationError(
            "File content is not a valid DOCX document."
        ) from exc


def _extract_docx_text(file_bytes: bytes) -> str:
    try:
        from docx import Document
    except ImportError as exc:
        raise DocumentProcessingError(
            "DOCX extraction requires the python-docx package."
        ) from exc

    try:
        document = Document(io.BytesIO(file_bytes))
    except Exception as exc:
        raise DocumentValidationError(
            "File content is not a valid DOCX document."
        ) from exc

    parts: list[str] = []
    current_size = 0
    max_text_size = get_max_docx_text_bytes()

    for paragraph in document.paragraphs:
        if paragraph.text.strip():
            current_size = _append_bounded_text(
                parts,
                paragraph.text,
                current_size,
                max_text_size,
            )

    for table in document.tables:
        for row in table.rows:
            values = [cell.text.strip() for cell in row.cells]
            current_size = _append_bounded_text(
                parts,
                " | ".join(values),
                current_size,
                max_text_size,
            )

    return "\n".join(parts).strip()


def _document_worker(connection: Any, operation: str, file_bytes: bytes) -> None:
    try:
        if operation == "inspect_pdf":
            result = _inspect_pdf(file_bytes)
        elif operation == "inspect_docx":
            result = _inspect_docx(file_bytes)
        elif operation == "extract_pdf":
            result = _extract_pdf_text(file_bytes)
        elif operation == "extract_docx":
            result = _extract_docx_text(file_bytes)
        else:
            raise DocumentProcessingError("Unsupported document operation.")
        connection.send(("ok", result))
    except DocumentValidationError as exc:
        connection.send(("validation", str(exc)))
    except DocumentProcessingError as exc:
        connection.send(("processing", str(exc)))
    except Exception:
        connection.send(("processing", "Document text extraction failed."))
    finally:
        connection.close()


def _run_document_worker(operation: str, file_bytes: bytes) -> Any:
    timeout = get_processing_timeout_seconds()
    context = multiprocessing.get_context("spawn")
    receive_connection, send_connection = context.Pipe(duplex=False)
    process = context.Process(
        target=_document_worker,
        args=(send_connection, operation, file_bytes),
        name="knowledge-document-processor",
        daemon=True,
    )

    try:
        process.start()
    except Exception as exc:
        receive_connection.close()
        send_connection.close()
        raise DocumentProcessingError(
            "Could not start bounded document processing."
        ) from exc

    send_connection.close()
    try:
        if not receive_connection.poll(timeout):
            raise DocumentProcessingTimeoutError(
                "Document processing exceeded the maximum allowed time."
            )

        try:
            result_type, result = receive_connection.recv()
        except EOFError as exc:
            raise DocumentProcessingError(
                "Document processing stopped unexpectedly."
            ) from exc

        if result_type == "validation":
            raise DocumentValidationError(result)
        if result_type == "processing":
            raise DocumentProcessingError(result)
        if result_type != "ok":
            raise DocumentProcessingError(
                "Document processing returned an invalid result."
            )
        return result
    finally:
        receive_connection.close()
        if process.is_alive():
            process.terminate()
            process.join(timeout=1)
            if process.is_alive():
                process.kill()
                process.join()
        else:
            process.join()
        process.close()


def extract_pdf_text(file_bytes: bytes) -> str:
    """Extract PDF text in a time-bounded worker process."""
    return _run_document_worker("extract_pdf", file_bytes)


def extract_docx_text(file_bytes: bytes) -> str:
    """Extract DOCX text in a time-bounded worker process."""
    return _run_document_worker("extract_docx", file_bytes)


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
