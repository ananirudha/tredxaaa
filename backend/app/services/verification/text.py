"""Text from uploaded documents: the PDF text layer first, then Tesseract OCR for scanned
pages and images. Runs in a worker thread (CPU-bound, synchronous libraries).

Nothing here guesses: a page that can't be read is reported as unreadable, never filled in.
"""

import io
import logging
import shutil
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal

from app.config import get_settings

log = logging.getLogger(__name__)

# A page with fewer characters than this in its text layer is treated as scanned.
MIN_TEXT_CHARS = 40
# Rendering scale for OCR (72 dpi x 3 = 216 dpi): readable for Tesseract, bounded memory.
OCR_SCALE = 3.0

Method = Literal["pdf_text", "ocr", "none"]


@dataclass
class DocumentText:
    pages: list[str] = field(default_factory=list)
    methods: set[Method] = field(default_factory=set)
    total_pages: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(self.pages)

    @property
    def readable(self) -> bool:
        return len(self.text.strip()) >= MIN_TEXT_CHARS


def tesseract_cmd() -> str | None:
    configured = get_settings().TESSERACT_CMD
    return shutil.which(configured or "tesseract")


@lru_cache
def _tesseract_works(cmd: str) -> bool:
    try:
        import pytesseract

        pytesseract.pytesseract.tesseract_cmd = cmd
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def ocr_available() -> bool:
    cmd = tesseract_cmd()
    return cmd is not None and _tesseract_works(cmd)


def _ocr_image(image: object) -> str:
    import pytesseract

    cmd = tesseract_cmd()
    if cmd is None:  # pragma: no cover - callers check ocr_available()
        raise RuntimeError("tesseract is not installed")
    pytesseract.pytesseract.tesseract_cmd = cmd
    text: str = pytesseract.image_to_string(image, lang=get_settings().OCR_LANGUAGES)
    return text


def _pdf_text(data: bytes, max_pages: int) -> DocumentText:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    result = DocumentText()
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            result.notes.append("The PDF is password-protected, so its text can't be read.")
            return result
        pages = list(reader.pages)
    except (PdfReadError, ValueError, KeyError, TypeError, OSError):
        result.notes.append("The PDF file is damaged or not a standard PDF.")
        return result
    result.total_pages = len(pages)
    scanned: list[int] = []
    for index, page in enumerate(pages[:max_pages]):
        try:
            text = page.extract_text() or ""
        except Exception:  # pypdf raises many types on odd content streams
            text = ""
        if len(text.strip()) >= MIN_TEXT_CHARS:
            result.methods.add("pdf_text")
        else:
            scanned.append(index)
        result.pages.append(text)
    if scanned:
        if ocr_available():
            _ocr_pdf_pages(data, scanned, result)
        else:
            result.notes.append(
                f"{len(scanned)} page(s) look scanned, and OCR isn't installed on the server, "
                "so their text couldn't be read."
            )
    if result.total_pages > max_pages:
        result.notes.append(f"Only the first {max_pages} of {result.total_pages} pages were read.")
    return result


def _ocr_pdf_pages(data: bytes, indexes: list[int], result: DocumentText) -> None:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except Exception:
        result.notes.append("Scanned pages couldn't be rendered for OCR.")
        return
    try:
        for index in indexes:
            page = pdf[index]
            try:
                image = page.render(scale=OCR_SCALE).to_pil()
                result.pages[index] = _ocr_image(image)
                result.methods.add("ocr")
            except Exception:
                result.notes.append(f"OCR failed on page {index + 1}.")
            finally:
                page.close()
    finally:
        pdf.close()


def _image_text(data: bytes) -> DocumentText:
    result = DocumentText(total_pages=1)
    if not ocr_available():
        result.notes.append(
            "This is an image, and OCR isn't installed on the server, so its text couldn't be read."
        )
        result.pages.append("")
        return result
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            result.pages.append(_ocr_image(image.convert("RGB")))
            result.methods.add("ocr")
    except (UnidentifiedImageError, OSError):
        result.notes.append("The image file couldn't be opened.")
        result.pages.append("")
    except Exception:
        result.notes.append("OCR failed on this image.")
        result.pages.append("")
    return result


def extract_text(data: bytes, content_type: str) -> DocumentText:
    max_pages = max(1, get_settings().VERIFICATION_MAX_PAGES)
    if content_type == "application/pdf":
        result = _pdf_text(data, max_pages)
    elif content_type in ("image/png", "image/jpeg"):
        result = _image_text(data)
    else:
        result = DocumentText(notes=["This file type can't be read."])
    if not result.readable and not result.notes:
        result.notes.append("No readable text was found in this document.")
    return result
