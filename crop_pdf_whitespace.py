"""
PDF White Border Cropper v0.4.0

Detects and removes white borders from PDF pages by adjusting the CropBox.
All OCR text layers, annotations, and other content are preserved.
Uses per-page cropping for optimal results on each page.
"""

from __future__ import annotations

import pathlib
import sys
import threading
from collections.abc import Callable

import pymupdf
from PIL import Image

# ── Configurable constants ──────────────────────────────────────────
RENDER_DPI = 150  # Resolution for content detection (higher = more accurate, slower)
WHITESPACE_THRESHOLD = 230  # Grayscale 0-255; pixels brighter than this = "white"
PADDING_POINTS = 2.0  # Extra padding around detected content (in PDF points)
MIN_CROP_RATIO = 0.98  # Skip if content area is > this fraction of page area


def find_content_bbox_pixels(pil_image: Image.Image, threshold: int) -> tuple | None:
    """Return (left, top, right, bottom) of content in pixel coords, or None if blank."""
    gray = pil_image.convert("L")
    binary = gray.point(lambda x: 0 if x > threshold else 255)
    return binary.getbbox()


def get_content_rect(
    page: pymupdf.Page, render_dpi: int, threshold: int
) -> pymupdf.Rect | None:
    """Analyze a page and return the content Rect in mediabox coordinates."""
    original_rotation = page.rotation
    original_cropbox = page.cropbox

    # Reset to full page for analysis
    page.set_cropbox(page.mediabox)
    page.set_rotation(0)

    # Render page to pixmap
    pix = page.get_pixmap(dpi=render_dpi)
    pil_img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

    # Detect content bounding box
    bbox = find_content_bbox_pixels(pil_img, threshold)

    # Restore original state
    page.set_cropbox(original_cropbox)
    page.set_rotation(original_rotation)

    if bbox is None:
        return None

    # Convert pixel coords to mediabox coords
    scale = 72.0 / render_dpi
    mb = page.mediabox

    content_rect = pymupdf.Rect(
        mb.x0 + bbox[0] * scale,
        mb.y0 + bbox[1] * scale,
        mb.x0 + bbox[2] * scale,
        mb.y0 + bbox[3] * scale,
    )
    return content_rect


def preview_page_crop(
    pdf_path: pathlib.Path,
    page_num: int = 0,
    render_dpi: int = RENDER_DPI,
    threshold: int = WHITESPACE_THRESHOLD,
    padding: float = PADDING_POINTS,
    preview_dpi: int = 72,
) -> tuple[Image.Image, Image.Image, pymupdf.Rect | None]:
    """Render page before/after crop for preview. Returns (before_img, after_img, crop_rect)."""
    doc = pymupdf.open(str(pdf_path))
    page = doc[page_num]
    mediabox = page.mediabox

    # Render "before" image
    pix_before = page.get_pixmap(dpi=preview_dpi)
    before_img = Image.frombytes("RGB", (pix_before.width, pix_before.height), pix_before.samples)

    # Detect content
    content_rect = get_content_rect(page, render_dpi, threshold)

    if content_rect is None:
        doc.close()
        return before_img, before_img.copy(), None

    # Compute crop rect
    padded_rect = pymupdf.Rect(
        content_rect.x0 - padding,
        content_rect.y0 - padding,
        content_rect.x1 + padding,
        content_rect.y1 + padding,
    )
    clamped = padded_rect & mediabox

    # Check if cropping is meaningful
    area_ratio = clamped.get_area() / mediabox.get_area()
    if area_ratio > MIN_CROP_RATIO:
        doc.close()
        return before_img, before_img.copy(), None

    # Apply crop and render "after"
    page.set_cropbox(clamped)
    pix_after = page.get_pixmap(dpi=preview_dpi)
    after_img = Image.frombytes("RGB", (pix_after.width, pix_after.height), pix_after.samples)

    doc.close()
    return before_img, after_img, clamped


def _log(msg: str, callback: Callable[[str], None] | None) -> None:
    """Send message to callback or fall back to print."""
    if callback:
        callback(msg)
    else:
        print(msg)


def process_pdf(
    pdf_path: pathlib.Path,
    output_path: pathlib.Path,
    render_dpi: int = RENDER_DPI,
    threshold: int = WHITESPACE_THRESHOLD,
    padding: float = PADDING_POINTS,
    log_callback: Callable[[str], None] | None = None,
    abort_event: threading.Event | None = None,
) -> bool:
    """Process a single PDF with per-page cropping. Returns True if cropped."""
    doc = pymupdf.open(str(pdf_path))

    any_cropped = False
    for page_num, page in enumerate(doc):
        # Check for abort
        if abort_event and abort_event.is_set():
            _log("  Aborted.", log_callback)
            doc.close()
            return False

        mediabox = page.mediabox
        content_rect = get_content_rect(page, render_dpi, threshold)

        if content_rect is None:
            _log(f"    Page {page_num + 1}: blank, skipping", log_callback)
            continue

        # Add padding
        padded_rect = pymupdf.Rect(
            content_rect.x0 - padding,
            content_rect.y0 - padding,
            content_rect.x1 + padding,
            content_rect.y1 + padding,
        )

        # Clamp to mediabox
        clamped = padded_rect & mediabox

        # Check if cropping is meaningful for this page
        area_ratio = clamped.get_area() / mediabox.get_area()
        if area_ratio > MIN_CROP_RATIO:
            _log(
                f"    Page {page_num + 1}: minimal whitespace ({area_ratio:.1%}), "
                f"skipping",
                log_callback,
            )
            continue

        page.set_cropbox(clamped)
        crop_pct = (1.0 - area_ratio) * 100
        _log(
            f"    Page {page_num + 1}: cropped ~{crop_pct:.0f}%",
            log_callback,
        )
        any_cropped = True

    if not any_cropped:
        _log(f"  Skipping (no pages needed cropping): {pdf_path.name}", log_callback)
        doc.close()
        return False

    doc.save(str(output_path))
    doc.close()
    _log(f"  -> Saved: {output_path.name}", log_callback)
    return True


def main():
    if len(sys.argv) < 2:
        print("Usage: python crop_pdf_whitespace.py <folder>")
        sys.exit(1)

    folder = pathlib.Path(sys.argv[1])

    if not folder.is_dir():
        print(f"Error: folder not found: {folder}")
        sys.exit(1)

    # Find PDFs, skip already-cropped files
    pdf_files = sorted(folder.glob("*.pdf"))
    pdf_files = [f for f in pdf_files if "CROPPED" not in f.stem]

    if not pdf_files:
        print("No PDF files found.")
        return

    print(f"Found {len(pdf_files)} PDF(s) to process.\n")

    cropped_count = 0
    for pdf_path in pdf_files:
        output_name = f"{pdf_path.stem} CROPPED.pdf"
        output_path = pdf_path.parent / output_name

        if output_path.exists():
            print(f"  Skipping (output exists): {output_name}")
            continue

        print(f"  Processing: {pdf_path.name}")
        if process_pdf(pdf_path, output_path):
            cropped_count += 1

    print(f"\nDone. Cropped {cropped_count} of {len(pdf_files)} PDF(s).")


if __name__ == "__main__":
    main()
