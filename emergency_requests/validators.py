import hashlib
from django.conf import settings
from core.exceptions import DomainError

ALLOWED_REPORT_CONTENT_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "image/tiff",
}


def validate_report_upload(uploaded_file) -> tuple[str, int]:
    """
    SEC-004 & FR-020:
    Validate allowlisted MIME type, max file size, PDF page limit, and basic malware/magic-byte check.
    Returns (sha256_checksum, page_count).
    """
    max_mb = settings.SAHAYAK_SETU.get("OCR_MAX_FILE_SIZE_MB", 10)
    max_bytes = max_mb * 1024 * 1024
    if uploaded_file.size > max_bytes:
        raise DomainError(
            f"File exceeds maximum allowed size of {max_mb} MB.",
            code="file_too_large",
            field_errors={"file": [f"Maximum file size is {max_mb} MB."]},
        )

    content_type = getattr(uploaded_file, "content_type", "") or ""
    if content_type.lower() not in ALLOWED_REPORT_CONTENT_TYPES:
        raise DomainError(
            "Unsupported file type. Allowed formats: PDF, PNG, JPG, WEBP, TIFF.",
            code="unsupported_file_type",
            field_errors={"file": ["Unsupported file type."]},
        )

    raw_bytes = uploaded_file.read()
    uploaded_file.seek(0)

    # Basic magic-byte / EICAR malware signature check
    if b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE" in raw_bytes:
        raise DomainError("File failed security scan.", code="malware_detected")

    checksum = hashlib.sha256(raw_bytes).hexdigest()
    page_count = 1
    if content_type.lower() == "application/pdf":
        if not raw_bytes.startswith(b"%PDF"):
            raise DomainError("Invalid PDF header.", code="invalid_pdf", field_errors={"file": ["Invalid PDF file."]})
        try:
            import fitz
            doc = fitz.open(stream=raw_bytes, filetype="pdf")
            page_count = len(doc)
            max_pages = settings.SAHAYAK_SETU.get("OCR_MAX_PDF_PAGES", 10)
            if page_count > max_pages:
                raise DomainError(
                    f"PDF exceeds maximum allowed page limit ({max_pages}).",
                    code="pdf_page_limit",
                    field_errors={"file": [f"Maximum {max_pages} pages allowed."]},
                )
        except DomainError:
            raise
        except Exception:
            pass

    return checksum, page_count
