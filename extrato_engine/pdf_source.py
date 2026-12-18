from __future__ import annotations

from dataclasses import dataclass
from typing import Callable
import os
import re

import fitz


@dataclass
class PdfPage:
    number: int
    text: str
    lines: list[str]
    words: list[tuple]
    width: float
    height: float
    ocr_used: bool = False
    ocr_error: str | None = None

    @property
    def source_mode(self) -> str:
        if not self.text.strip():
            return "unreadable"
        return "ocr" if self.ocr_used else "digital_text"


def _ocr_page(page) -> str:
    from PIL import Image, ImageEnhance, ImageFilter
    import pytesseract
    import io

    configured_binary = os.environ.get('TESSERACT_CMD')
    if configured_binary:
        pytesseract.pytesseract.tesseract_cmd = configured_binary

    scale = 2.3
    render_width = page.rect.width * scale
    render_height = page.rect.height * scale
    if render_width > 8000 or render_height > 8000 or render_width * render_height > 30_000_000:
        raise ValueError("Dimensões da página excedem o limite seguro para OCR.")
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
    img = ImageEnhance.Contrast(img).enhance(1.7)
    img = img.filter(ImageFilter.SHARPEN)
    return pytesseract.image_to_string(
        img, lang=os.environ.get("ESCRITURA_OCR_LANG", "por"), config="--psm 6", timeout=120
    ) or ""


def load_pdf(
    path: str,
    *,
    ocr_page: Callable | None = None,
    force_ocr_pages: set[int] | None = None,
) -> tuple[list[PdfPage], str]:
    """Extract digital text and OCR blank, likely mixed, or explicitly selected pages.

    OCR is page-scoped: a digital page no longer suppresses OCR on scanned
    pages in the same PDF. OCR errors are retained on the page record rather
    than silently converted into a successful empty extraction.
    """
    try:
        doc = fitz.open(path)
    except Exception as e:
        raise ValueError(f"PDF inválido ou não pôde ser aberto: {e}") from e

    try:
        if doc.is_encrypted and not doc.authenticate(""):
            raise ValueError("PDF protegido por senha")

        pages: list[PdfPage] = []
        texts: list[str] = []
        ocr = ocr_page or _ocr_page

        for index, page in enumerate(doc):
            text = page.get_text("text") or ""
            words = page.get_text("words") or []
            ocr_used = False
            ocr_error = None

            # Large raster content with little digital evidence may be a scanned
            # transaction table under a digital header. Do not OCR small logos.
            try:
                area = max(page.rect.get_area(), 1)
                substantial_image = any(
                    (fitz.Rect(info["bbox"]) & page.rect).get_area() / area >= 0.20
                    for info in page.get_image_info()
                )
            except Exception:
                substantial_image = False
            monetary_lines = sum(bool(re.search(r"\d+[,.]\d{2}\b", line)) for line in text.splitlines())
            needs_ocr = (not text.strip() or index + 1 in (force_ocr_pages or set())
                         or (substantial_image and monetary_lines < 3))
            if needs_ocr:
                digital = text
                try:
                    recognized = ocr(page) or ""
                    if recognized.strip():
                        # Full-page OCR already includes the header. Avoid concatenating
                        # two versions of the same lines and duplicating transactions.
                        text = recognized
                        words = []
                        ocr_used = True
                        if digital.strip() and not re.search(r"\d+[,.]\d{2}\b", recognized) and monetary_lines:
                            text = digital
                            words = page.get_text("words") or []
                            ocr_used = False
                            ocr_error = "OCR não recuperou valores presentes na camada digital."
                    else:
                        ocr_error = "OCR não identificou texto utilizável nesta página."
                except Exception as exc:
                    ocr_error = f"Falha no OCR: {type(exc).__name__}"

            lines = [line.strip() for line in text.splitlines() if line.strip()]
            pages.append(
                PdfPage(
                    index + 1,
                    text,
                    lines,
                    words,
                    page.rect.width,
                    page.rect.height,
                    ocr_used,
                    ocr_error,
                )
            )
            texts.append(text)

        return pages, "\n".join(texts)
    finally:
        doc.close()
