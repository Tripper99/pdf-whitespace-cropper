"""
PDF White Border Cropper v0.2.0

Detects and removes white borders from PDF pages by adjusting the CropBox.
All OCR text layers, annotations, and other content are preserved.
"""

import pathlib
import sys

import pymupdf
from PIL import Image

# ── Configurable constants ──────────────────────────────────────────
RENDER_DPI = 150  # Resolution for content detection (higher = more accurate, slower)
WHITESPACE_THRESHOLD = 230  # Grayscale 0-255; pixels brighter than this = "white"
PADDING_POINTS = 2.0  # Extra padding around detected content (in PDF points)
MIN_CROP_RATIO = 0.98  # Skip if content area is > this fraction of page area

TARGET_FOLDER = pathlib.Path(
    "/Users/danjosefsson/Library/CloudStorage/Dropbox/Dokument/Programmering/"
    "Python/App Ta bort tomrum i pdf-er/Test-pdfs"
)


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


def union_rects(rects: list[pymupdf.Rect]) -> pymupdf.Rect:
    """Return the smallest Rect containing all given Rects."""
    result = rects[0]
    for r in rects[1:]:
        result = result | r
    return result


def process_pdf(
    pdf_path: pathlib.Path,
    output_path: pathlib.Path,
    render_dpi: int = RENDER_DPI,
    threshold: int = WHITESPACE_THRESHOLD,
    padding: float = PADDING_POINTS,
) -> bool:
    """Process a single PDF. Returns True if cropped, False if skipped."""
    doc = pymupdf.open(str(pdf_path))

    # Phase 1: Analyze all pages
    content_rects = []
    for page in doc:
        rect = get_content_rect(page, render_dpi, threshold)
        if rect is not None:
            content_rects.append(rect)

    if not content_rects:
        print(f"  Skipping (all pages appear blank): {pdf_path.name}")
        doc.close()
        return False

    # Phase 2: Compute unified crop rect (union of all pages)
    unified_rect = union_rects(content_rects)

    # Add padding
    padded_rect = pymupdf.Rect(
        unified_rect.x0 - padding,
        unified_rect.y0 - padding,
        unified_rect.x1 + padding,
        unified_rect.y1 + padding,
    )

    # Check if cropping is meaningful
    first_page = doc[0]
    mediabox = first_page.mediabox
    area_ratio = padded_rect.get_area() / mediabox.get_area()
    if area_ratio > MIN_CROP_RATIO:
        print(f"  Skipping (minimal whitespace, {area_ratio:.1%}): {pdf_path.name}")
        doc.close()
        return False

    # Phase 3: Apply cropbox to all pages
    for page in doc:
        clamped = padded_rect & page.mediabox  # Clamp to mediabox
        page.set_cropbox(clamped)

    doc.save(str(output_path))
    doc.close()

    crop_pct = (1.0 - area_ratio) * 100
    print(f"  Saved: {output_path.name} (removed ~{crop_pct:.0f}% whitespace)")
    return True


def main():
    folder = TARGET_FOLDER
    if len(sys.argv) > 1:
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
