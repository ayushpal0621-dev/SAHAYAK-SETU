import re
from dataclasses import dataclass, field
from typing import List, Dict, Optional
from django.conf import settings
from django.utils import timezone
from core.adapters.base import BaseAdapter


@dataclass
class ExtractedCandidate:
    field_key: str
    value: str
    confidence: float
    source_page: int = 1
    source_region: str = ""
    has_conflict: bool = False
    conflict_values: List[str] = field(default_factory=list)


@dataclass
class OCRResult:
    success: bool
    engine_version: str
    processed_at: str
    candidates: List[ExtractedCandidate] = field(default_factory=list)
    error_message: str = ""


BLOOD_GROUP_PATTERN = re.compile(r"\b(AB|A|B|O)\s*([+-]|pos(?:itive)?|neg(?:ative)?)(?=$|\s|[,;.)])", re.IGNORECASE)
COMPONENT_PATTERNS = {
    "PRBC": re.compile(r"\b(PRBC|packed\s*red\s*blood\s*cells?|packed\s*cells?|red\s*cells?)\b", re.IGNORECASE),
    "WHOLE_BLOOD": re.compile(r"\b(whole\s*blood)\b", re.IGNORECASE),
    "FFP": re.compile(r"\b(FFP|fresh\s*frozen\s*plasma)\b", re.IGNORECASE),
    "PLATELETS": re.compile(r"\b(platelets?|RDP|SDP)\b", re.IGNORECASE),
    "CRYOPRECIPITATE": re.compile(r"\b(cryoprecipitate|cryo)\b", re.IGNORECASE),
}
QUANTITY_PATTERN = re.compile(r"\b(?:qty|quantity|units?|bags?|order(?:ed)?)[\s:=-]*(\d{1,3})\s*(units?|ml)?\b", re.IGNORECASE)
ENCOUNTER_PATTERN = re.compile(r"\b(?:patient\s*(?:id|ref)|encounter|uhid|mrn|ipd)[\s:#-]*([A-Z0-9-]{4,24})\b", re.IGNORECASE)


def _normalize_blood_group(group: str, rh: str) -> str:
    g = group.upper().strip()
    r = rh.lower().strip()
    sign = "+" if r in ("+", "pos", "positive") else "-"
    return f"{g}{sign}"


def parse_clinical_text_pages(pages_text: List[str], base_confidence: float = 0.85) -> List[ExtractedCandidate]:
    """
    Parse candidate blood request fields from page-by-page OCR text.
    Detects conflicting values across pages (e.g., O+ on page 1 vs A- on page 2).
    """
    blood_groups_by_page: List[tuple[str, int, str]] = []
    components_by_page: List[tuple[str, int, str]] = []
    quantities_by_page: List[tuple[str, int, str]] = []
    encounters_by_page: List[tuple[str, int, str]] = []

    for page_idx, text in enumerate(pages_text, start=1):
        if not text:
            continue
        for m in BLOOD_GROUP_PATTERN.finditer(text):
            val = _normalize_blood_group(m.group(1), m.group(2))
            blood_groups_by_page.append((val, page_idx, m.group(0).strip()))

        for comp_code, pat in COMPONENT_PATTERNS.items():
            m = pat.search(text)
            if m:
                components_by_page.append((comp_code, page_idx, m.group(0).strip()))
                break

        m_qty = QUANTITY_PATTERN.search(text)
        if m_qty:
            quantities_by_page.append((m_qty.group(1), page_idx, m_qty.group(0).strip()))

        m_enc = ENCOUNTER_PATTERN.search(text)
        if m_enc:
            encounters_by_page.append((m_enc.group(1), page_idx, m_enc.group(0).strip()))

    candidates: List[ExtractedCandidate] = []

    def _add_candidate(field_key: str, matches: List[tuple[str, int, str]], conf: float):
        if not matches:
            return
        distinct = list(dict.fromkeys(v for v, _, _ in matches))
        first_val, first_page, first_region = matches[0]
        has_conflict = len(distinct) > 1
        candidates.append(
            ExtractedCandidate(
                field_key=field_key,
                value=first_val,
                confidence=round(conf * (0.55 if has_conflict else 1.0), 2),
                source_page=first_page,
                source_region=first_region[:100],
                has_conflict=has_conflict,
                conflict_values=distinct if has_conflict else [],
            )
        )

    _add_candidate("blood_group", blood_groups_by_page, base_confidence)
    _add_candidate("component", components_by_page, base_confidence - 0.05)
    _add_candidate("quantity_requested", quantities_by_page, base_confidence - 0.05)
    _add_candidate("patient_ref_text", encounters_by_page, base_confidence - 0.10)
    return candidates


class TesseractPyMuPDFOCRAdapter(BaseAdapter):
    """Real OCR adapter using PyMuPDF (for PDFs) and Tesseract + Pillow (for images)."""

    name = "tesseract_pymupdf"
    mode = "local"

    def extract(self, file_path: str, content_type: str) -> OCRResult:
        now_iso = timezone.now().isoformat()
        max_pages = settings.SAHAYAK_SETU.get("OCR_MAX_PDF_PAGES", 10)
        try:
            pages_text: List[str] = []
            engine_version = "pymupdf+tesseract"
            if content_type == "application/pdf" or file_path.lower().endswith(".pdf"):
                import fitz  # PyMuPDF
                doc = fitz.open(file_path)
                for idx in range(min(len(doc), max_pages)):
                    page = doc[idx]
                    txt = page.get_text("text").strip()
                    if not txt:
                        # Fallback to rendering page and running Tesseract OCR
                        import pytesseract
                        from PIL import Image
                        import io
                        pix = page.get_pixmap(dpi=150)
                        img = Image.open(io.BytesIO(pix.tobytes("png")))
                        txt = pytesseract.image_to_string(img)
                    pages_text.append(txt)
                engine_version = f"PyMuPDF-{fitz.__version__}"
            else:
                import pytesseract
                from PIL import Image
                img = Image.open(file_path)
                txt = pytesseract.image_to_string(img)
                pages_text.append(txt)
                try:
                    ver = pytesseract.get_tesseract_version()
                    engine_version = f"Tesseract-{ver}"
                except Exception:
                    engine_version = "Tesseract"

            candidates = parse_clinical_text_pages(pages_text)
            self.healthy = True
            return OCRResult(
                success=True,
                engine_version=engine_version,
                processed_at=now_iso,
                candidates=candidates,
            )
        except Exception as exc:
            self.healthy = False
            self.last_error = str(exc)
            return OCRResult(
                success=False,
                engine_version="tesseract_pymupdf",
                processed_at=now_iso,
                candidates=[],
                error_message="OCR extraction failed; manual entry remains available.",
            )


def get_ocr_adapter() -> TesseractPyMuPDFOCRAdapter:
    return TesseractPyMuPDFOCRAdapter()
