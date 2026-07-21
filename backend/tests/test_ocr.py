"""Unit tests for the pure OCR node logic (app.workers.nodes.ocr).

These inject a fake ``download`` so they need neither object storage nor the
Tesseract binary. The image happy-path test is gated on Tesseract + Pillow being
available and is skipped otherwise.

Run:  cd backend && source .venv/bin/activate && pytest tests/test_ocr.py -v
"""

from __future__ import annotations

import importlib.util

import pytest

from app.workers.nodes.ocr import OcrNodeError, _detect_kind, execute


def _dl(data: bytes):
    return lambda _key: data


# --------------------------------------------------------------------------- #
# Type detection
# --------------------------------------------------------------------------- #
def test_detect_kind_by_content_type():
    assert _detect_kind(None, "image/png", b"") == "image"
    assert _detect_kind(None, "application/pdf", b"") == "pdf"


def test_detect_kind_by_extension():
    assert _detect_kind("scan.JPG", None, b"") == "image"
    assert _detect_kind("doc.pdf", None, b"") == "pdf"


def test_detect_kind_by_magic_bytes():
    assert _detect_kind(None, None, b"%PDF-1.7 ...") == "pdf"
    assert _detect_kind(None, None, b"\x89PNG\r\n\x1a\n....") == "image"


def test_detect_kind_unsupported():
    assert _detect_kind("notes.txt", "text/plain", b"just text") == "unsupported"


# --------------------------------------------------------------------------- #
# Error handling in execute()
# --------------------------------------------------------------------------- #
def test_missing_file_ref_raises():
    with pytest.raises(OcrNodeError, match="no input file"):
        execute({}, {}, download=_dl(b"whatever"))


def test_finds_file_key_in_upstream():
    # Unsupported bytes, but proves the file_key is picked up from upstream.
    upstream = {"upload_1": {"file_key": "k", "filename": "a.txt", "content_type": "text/plain"}}
    with pytest.raises(OcrNodeError, match="Unsupported file type"):
        execute({}, upstream, download=_dl(b"plain text"))


def test_empty_file_raises():
    with pytest.raises(OcrNodeError, match="empty"):
        execute({"file_key": "k"}, {}, download=_dl(b""))


def test_unsupported_type_raises():
    with pytest.raises(OcrNodeError, match="Unsupported file type"):
        execute(
            {"file_key": "k", "filename": "a.bin", "content_type": "application/octet-stream"},
            {},
            download=_dl(b"\x00\x01\x02not an image"),
        )


def test_corrupt_image_raises():
    # Looks like a PNG by magic bytes, but the payload is garbage.
    corrupt = b"\x89PNG\r\n\x1a\n" + b"garbage-not-a-real-png"
    with pytest.raises(OcrNodeError):
        execute({"file_key": "k", "content_type": "image/png"}, {}, download=_dl(corrupt))


# --------------------------------------------------------------------------- #
# Happy path (image) — requires Tesseract + Pillow.
# --------------------------------------------------------------------------- #
def _ocr_stack_available() -> bool:
    if importlib.util.find_spec("PIL") is None:
        return False
    if importlib.util.find_spec("pytesseract") is None:
        return False
    try:
        import pytesseract

        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _ocr_stack_available(), reason="Tesseract/Pillow not available")
def test_image_ocr_extracts_text():
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (320, 90), "white")
    ImageDraw.Draw(img).text((10, 30), "HELLO OCR", fill="black")
    import io

    buf = io.BytesIO()
    img.save(buf, format="PNG")

    out = execute(
        {"file_key": "k", "content_type": "image/png"},
        {},
        download=_dl(buf.getvalue()),
    )
    assert out["source_kind"] == "image"
    assert "HELLO" in out["text"].upper()
    assert out["char_count"] > 0
