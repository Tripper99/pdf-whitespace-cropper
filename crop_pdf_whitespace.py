"""
PDF White Border Cropper v0.3.0

Detects and removes white borders from PDF pages by adjusting the CropBox.
All OCR text layers, annotations, and other content are preserved.
Uses per-page cropping for optimal results on each page.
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


def process_pdf(
    pdf_path: pathlib.Path,
    output_path: pathlib.Path,
    render_dpi: int = RENDER_DPI,
    threshold: int = WHITESPACE_THRESHOLD,
    padding: float = PADDING_POINTS,
) -> bool:
    """Process a single PDF with per-page cropping. Returns True if cropped."""
    doc = pymupdf.open(str(pdf_path))

    any_cropped = False
    for page_num, page in enumerate(doc):
        mediabox = page.mediabox
        content_rect = get_content_rect(page, render_dpi, threshold)

        if content_rect is None:
            print(f"    Page {page_num + 1}: blank, skipping")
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
            print(
                f"    Page {page_num + 1}: minimal whitespace ({area_ratio:.1%}), "
                f"skipping"
            )
            continue

        page.set_cropbox(clamped)
        crop_pct = (1.0 - area_ratio) * 100
        print(
            f"    Page {page_num + 1}: mediabox={mediabox}, "
            f"content={content_rect}, cropped ~{crop_pct:.0f}%"
        )
        any_cropped = True

    if not any_cropped:
        print(f"  Skipping (no pages needed cropping): {pdf_path.name}")
        doc.close()
        return False

    doc.save(str(output_path))
    doc.close()
    print(f"  -> Saved: {output_path.name}")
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
