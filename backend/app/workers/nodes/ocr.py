"""Real executor for the "ocr" node type.

Reads a ``file_key`` produced by an upstream File Upload node, downloads the
bytes from object storage, and extracts text:

  * images (PNG/JPEG/BMP/GIF/TIFF/WebP) -> Tesseract via ``pytesseract``
  * PDFs -> per-page embedded text via ``pypdf``

The extracted text is returned in ``output_data`` so downstream nodes (AI
Processing, HTTP Request, ...) can consume it.

Failure handling: unsupported type, unreadable/corrupt file, and empty
extraction all raise :class:`OcrNodeError` with a clear message. OCR failures are
*permanent* (``transient=False``) — retrying the same bytes won't help — so the
orchestrator marks the node failed without burning retries.

The heavy imports (PIL / pytesseract / pypdf) are done lazily inside the
functions that need them so this module (and its error type) stays importable in
environments without the OCR system deps.
"""

from __future__ import annotations

import io
from typing import Any, Callable

# Extensions / magic-byte sniffing for type detection when metadata is missing.
_IMAGE_EXTS = {"png", "jpg", "jpeg", "bmp", "gif", "tif", "tiff", "webp"}
_IMAGE_CONTENT_HINTS = ("image/",)
_PDF_CONTENT_HINTS = ("application/pdf", "application/x-pdf")

# Cap stored text so a huge document doesn't dump megabytes into JSONB.
MAX_TEXT_CHARS = 100_000


class OcrNodeError(Exception):
    """Raised on any OCR failure. Permanent by default (retrying won't help)."""

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


def _resolve_file_ref(
    node_config: dict[str, Any],
    upstream_outputs: dict[str, Any],
) -> dict[str, Any]:
    """Find the file to OCR: an explicit ``file_key`` in config wins, otherwise
    the first upstream output that carries a ``file_key`` (i.e. a File Upload
    node). Returns a dict with file_key + any known filename/content_type."""
    explicit = node_config.get("file_key")
    if isinstance(explicit, str) and explicit.strip():
        return {
            "file_key": explicit.strip(),
            "filename": node_config.get("filename"),
            "content_type": node_config.get("content_type"),
        }

    for output in upstream_outputs.values():
        if isinstance(output, dict) and output.get("file_key"):
            return {
                "file_key": output["file_key"],
                "filename": output.get("filename"),
                "content_type": output.get("content_type"),
            }

    raise OcrNodeError(
        "OCR node has no input file: connect a File Upload node upstream, or set "
        "a file_key in the node config."
    )


def _detect_kind(filename: str | None, content_type: str | None, data: bytes) -> str:
    """Return "image", "pdf", or "unsupported" using content-type, then file
    extension, then magic bytes."""
    ct = (content_type or "").lower()
    if any(h in ct for h in _PDF_CONTENT_HINTS):
        return "pdf"
    if any(ct.startswith(h) for h in _IMAGE_CONTENT_HINTS):
        return "image"

    ext = ""
    if filename and "." in filename:
        ext = filename.rsplit(".", 1)[-1].lower()
    if ext == "pdf":
        return "pdf"
    if ext in _IMAGE_EXTS:
        return "image"

    # Magic-byte sniffing as a last resort.
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff" or data[:2] in (
        b"BM",
    ) or data[:4] in (b"GIF8", b"II*\x00", b"MM\x00*", b"RIFF"):
        return "image"

    return "unsupported"


def _ocr_image(data: bytes) -> str:
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as exc:  # pragma: no cover - environment issue
        raise OcrNodeError(f"Image OCR unavailable: {exc}") from exc
    import pytesseract
    from pytesseract import TesseractNotFoundError

    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except UnidentifiedImageError as exc:
        raise OcrNodeError("Could not read the image (unsupported or corrupt).") from exc
    except Exception as exc:  # noqa: BLE001 - decode failures -> clear message
        raise OcrNodeError(f"Could not read the image: {exc}") from exc

    try:
        return pytesseract.image_to_string(image)
    except TesseractNotFoundError as exc:
        # The engine binary is missing — an environment problem, not the file's
        # fault. Transient so an ops fix + retry can recover.
        raise OcrNodeError(
            "Tesseract OCR engine is not installed in the worker.", transient=True
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise OcrNodeError(f"OCR failed on the image: {exc}") from exc


def _extract_pdf(data: bytes) -> tuple[str, int]:
    """Extract embedded text per page. Returns (text, page_count)."""
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:  # pragma: no cover - environment issue
        raise OcrNodeError(f"PDF extraction unavailable: {exc}") from exc

    try:
        reader = PdfReader(io.BytesIO(data))
    except PdfReadError as exc:
        raise OcrNodeError("Could not read the PDF (corrupt or invalid).") from exc
    except Exception as exc:  # noqa: BLE001
        raise OcrNodeError(f"Could not read the PDF: {exc}") from exc

    pages: list[str] = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - skip a bad page, keep the rest
            pages.append("")
    return "\n\n".join(pages).strip(), len(reader.pages)


def execute(
    node_config: dict[str, Any],
    upstream_outputs: dict[str, Any] | None = None,
    *,
    download: Callable[[str], bytes] | None = None,
) -> dict[str, Any]:
    """Download the upstream file and extract its text.

    ``download`` defaults to ``storage.download_bytes`` but can be injected for
    tests. Returns the output dict; raises :class:`OcrNodeError` on any failure.
    """
    node_config = node_config or {}
    upstream_outputs = upstream_outputs or {}

    if download is None:
        from app.services.storage import download_bytes as download

    ref = _resolve_file_ref(node_config, upstream_outputs)
    file_key = ref["file_key"]

    try:
        data = download(file_key)
    except Exception as exc:  # noqa: BLE001 - storage/network -> retryable
        raise OcrNodeError(
            f"Could not download file '{file_key}': {exc}", transient=True
        ) from exc

    if not data:
        raise OcrNodeError(f"File '{file_key}' is empty — nothing to OCR.")

    kind = _detect_kind(ref.get("filename"), ref.get("content_type"), data)
    page_count: int | None = None

    if kind == "image":
        text = _ocr_image(data)
    elif kind == "pdf":
        text, page_count = _extract_pdf(data)
    else:
        raise OcrNodeError(
            "Unsupported file type for OCR "
            f"(filename={ref.get('filename')!r}, content_type={ref.get('content_type')!r}). "
            "Supported: images (PNG/JPEG/BMP/GIF/TIFF/WebP) and PDF."
        )

    text = (text or "").strip()
    if not text:
        raise OcrNodeError(
            "OCR produced no text. The file may be blank, low quality, or contain "
            "no recognizable text."
        )

    truncated = len(text) > MAX_TEXT_CHARS
    output: dict[str, Any] = {
        "file_key": file_key,
        "filename": ref.get("filename"),
        "content_type": ref.get("content_type"),
        "source_kind": kind,
        "text": text[:MAX_TEXT_CHARS],
        "char_count": len(text),
        "truncated": truncated,
    }
    if page_count is not None:
        output["page_count"] = page_count
    return output
