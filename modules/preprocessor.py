"""
modules/preprocessor.py
-----------------------
Handles image loading from various sources (uploaded file, camera, PDF)
and applies pre-processing pipeline to improve OCR accuracy.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Iterator, Optional

import cv2
import numpy as np
from PIL import Image, ImageOps


# ---------------------------------------------------------------------------
# Source loading
# ---------------------------------------------------------------------------

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MAX_PDF_PAGES = 100
MAX_RENDER_PIXELS = 16_000_000
MAX_TOTAL_RENDER_PIXELS = 60_000_000
_ALLOWED_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".pdf": "PDF"}


def validate_document(raw: bytes, name: str = "") -> dict:
    """Validate bytes before decoding; no extension-only trust or file execution."""
    if not raw or len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("Dokumen kosong atau melebihi batas 25 MB.")
    extension = Path(name).suffix.lower()
    if name and extension not in _ALLOWED_FORMATS:
        raise ValueError("Format dokumen harus JPG, JPEG, PNG, atau PDF.")
    try:
        if raw.startswith(b"%PDF"):
            import pymupdf
            with pymupdf.open(stream=raw, filetype="pdf") as doc:
                if doc.needs_pass:
                    raise ValueError("PDF terkunci; unggah dokumen tanpa kata sandi.")
                count = len(doc)
                if not 1 <= count <= MAX_PDF_PAGES:
                    raise ValueError("Jumlah halaman PDF harus 1 sampai 100.")
                result = {"format": "PDF", "page_count": count}
        else:
            with Image.open(io.BytesIO(raw)) as image:
                if image.format not in ("JPEG", "PNG"):
                    raise ValueError("Format gambar tidak didukung.")
                w, h = image.size
                if min(w, h) < 32 or w * h > MAX_IMAGE_PIXELS:
                    raise ValueError("Dimensi gambar tidak valid atau terlalu besar.")
                result = {"format": image.format, "page_count": 1, "width": w, "height": h}
                image.verify()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Dokumen rusak atau format tidak dapat dibaca.") from exc
    if extension and _ALLOWED_FORMATS[extension] != result["format"]:
        raise ValueError("Ekstensi dan format asli dokumen tidak sesuai.")
    return {**result, "size_bytes": len(raw)}


def iter_document_pages(raw: bytes, name: str = "", selected_pages: list[int] | None = None,
                        *, pixel_budget: int = MAX_RENDER_PIXELS) -> Iterator[Image.Image]:
    """Decode one page at a time; callers must release each image before advancing.

    Input and raster budgets remain enforced. A PDF stays open only for the
    iterator lifetime; closing the generator releases it even after cancellation.
    """
    if type(pixel_budget) is not int or pixel_budget < 1:
        raise ValueError("Batas raster tidak valid.")
    info = validate_document(raw, name)
    indices = list(range(info["page_count"])) if selected_pages is None else list(selected_pages)
    if not indices or len(set(indices)) != len(indices):
        raise ValueError("Pilih halaman dokumen yang berbeda dan tidak kosong.")
    if any(type(i) is not int or not 0 <= i < info["page_count"] for i in indices):
        raise ValueError("Nomor halaman tidak tersedia.")
    if info["format"] == "PDF":
        import pymupdf
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            budget = min(MAX_RENDER_PIXELS, pixel_budget)
            for index in indices:
                yield _render_page(doc.load_page(index), budget)
    else:
        with Image.open(io.BytesIO(raw)) as image:
            yield ImageOps.exif_transpose(image).convert("RGB")


def load_document_pages(raw: bytes, name: str = "", selected_pages: list[int] | None = None) -> list[Image.Image]:
    """Compatibility helper; background processing uses lazy page access instead."""
    count = len(selected_pages) if selected_pages is not None else validate_document(raw, name)["page_count"]
    budget = min(MAX_RENDER_PIXELS, MAX_TOTAL_RENDER_PIXELS // max(1, count))
    return list(iter_document_pages(raw, name, selected_pages, pixel_budget=budget))


def _render_page(page, pixel_budget: int = MAX_RENDER_PIXELS) -> Image.Image:
    import pymupdf
    w, h = page.rect.width, page.rect.height
    if w <= 0 or h <= 0:
        raise ValueError("Dimensi halaman PDF tidak valid.")
    scale = min(2.0, (pixel_budget / (w * h)) ** 0.5)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
    return Image.frombytes("RGB", [pix.width, pix.height], pix.samples)


def load_image_from_source(source) -> Optional[Image.Image]:
    """Legacy single-page preview; use load_document_pages for extraction."""
    if source is None:
        return None
    raw = source.getvalue() if hasattr(source, "getvalue") else source.read() if hasattr(source, "read") else source
    if not isinstance(raw, (bytes, bytearray)):
        return None
    try:
        return load_document_pages(bytes(raw), getattr(source, "name", ""), [0])[0]
    except ValueError:
        return None


def get_pdf_page_count(raw: bytes) -> int:
    try:
        return validate_document(raw, "scan.pdf")["page_count"]
    except ValueError:
        return 0


def render_pdf_page(raw: bytes, page_index: int = 0) -> Optional[Image.Image]:
    try:
        return load_document_pages(raw, "scan.pdf", [page_index])[0]
    except ValueError:
        return None


def _pdf_first_page(raw: bytes) -> Optional[Image.Image]:
    return render_pdf_page(raw, 0)


def image_quality_warnings(image: Image.Image) -> list[str]:
    """Provide observable blur/exposure hints, never an AI accuracy percentage."""
    sample = image.copy()
    sample.thumbnail((1200, 1200))
    gray = cv2.cvtColor(np.asarray(sample.convert("RGB")), cv2.COLOR_RGB2GRAY)
    warnings = []
    if cv2.Laplacian(gray, cv2.CV_64F).var() < 45:
        warnings.append("Gambar mungkin buram. Periksa ketajaman tulisan.")
    if float(np.mean(gray)) < 65:
        warnings.append("Gambar gelap. Tambahkan pencahayaan atau gunakan mode Dokumen gelap.")
    if float(np.mean(gray > 250)) > 0.85:
        warnings.append("Gambar sangat terang; pastikan tulisan tidak memudar.")
    if min(image.size) < 600:
        warnings.append("Resolusi rendah. Foto ulang jika tulisan sulit dibaca.")
    return warnings


# ---------------------------------------------------------------------------
# Pre-processing pipeline
# ---------------------------------------------------------------------------

PREPROCESS_MODES = {
    "normal": {"label": "Normal", "short": "Normal", "desc": "Pertahankan detail asli untuk dokumen yang jelas."},
    "faded": {"label": "Dokumen pudar", "short": "Kontras ringan", "desc": "Tingkatkan kontras tanpa menghapus tinta tipis."},
    "dark": {"label": "Dokumen gelap", "short": "Pencahayaan", "desc": "Perbaiki pencahayaan lokal."},
    "yellowed": {"label": "Dokumen menguning", "short": "Grayscale + CLAHE", "desc": "Kurangi warna kertas dan tingkatkan kontras."},
    "manual": {"label": "Penyesuaian manual", "short": "Manual", "desc": "Gunakan rotasi, crop, dan deskew sesuai kebutuhan."},
    "adaptive": {"label": "Threshold adaptif", "short": "Threshold adaptif", "desc": "Untuk bayangan yang tidak merata; periksa detail hasilnya."},
    "otsu": {
        "label": "Otomatis (CLAHE + Gaussian + Otsu)",
        "short": "CLAHE + Gaussian + Otsu",
        "desc": "Optimal untuk kertas buram, teks pudar, dan pencahayaan tidak merata.",
    },
    "clahe": {
        "label": "Ringan (Grayscale + CLAHE)",
        "short": "Grayscale + CLAHE",
        "desc": "Ramah untuk tinta tipis atau teks perusahaan yang tertimpa stempel basah.",
    },
    "original": {
        "label": "Tanpa Olah (Citra RGB Asli)",
        "short": "Citra RGB Asli",
        "desc": "Cocok untuk hasil scan digital yang sudah bersih atau uji ablasi.",
    },
}


def preprocess_image(pil_img: Image.Image, mode: str = "normal") -> Image.Image:
    """
    Apply image enhancement optimised for OCR on document scans / photos.

    Modes
    -----
    - ``"otsu"`` (default): Grayscale -> CLAHE -> Gaussian Blur -> Otsu binarisation
    - ``"clahe"``: Grayscale -> CLAHE contrast enhancement (keeps soft strokes / stamps)
    - ``"original"``: Raw RGB image without binarisation or contrast filtering

    Parameters
    ----------
    pil_img : PIL.Image.Image  — original colour image
    mode    : str              — one of ``"otsu"``, ``"clahe"``, ``"original"``

    Returns
    -------
    PIL.Image.Image  — RGB PIL Image compatible with OCR engines
    """
    if pil_img is None:
        raise ValueError("preprocess_image received None.")

    mode_key = (mode or "normal").strip().lower()
    if mode_key not in PREPROCESS_MODES:
        mode_key = "normal"

    rgb_img = pil_img.convert("RGB")
    if mode_key in ("original", "normal", "manual"):
        return rgb_img.copy()

    # Step 1: Grayscale via numpy / OpenCV
    arr = np.array(rgb_img)
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)

    # Step 2: CLAHE — improve local contrast (good for low-light photos)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    enhanced = clahe.apply(gray)

    if mode_key in ("clahe", "faded", "yellowed"):
        return Image.fromarray(enhanced).convert("RGB")
    if mode_key == "dark":
        light = cv2.LUT(enhanced, np.array([min(255, (i / 255.0) ** 0.7 * 255) for i in range(256)], dtype=np.uint8))
        return Image.fromarray(light).convert("RGB")
    if mode_key == "adaptive":
        binary = cv2.adaptiveThreshold(enhanced, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 11)
        return Image.fromarray(binary).convert("RGB")
    # Step 3: Gaussian blur to reduce noise before thresholding
    blurred = cv2.GaussianBlur(enhanced, (3, 3), 0)

    # Step 4: Adaptive (Otsu) binarisation
    _, binary = cv2.threshold(
        blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )

    # Convert back to PIL RGB for OCR engine compatibility
    result = Image.fromarray(binary).convert("RGB")
    return result



def prepare_ocr_image(image: Image.Image, mode: str = "normal") -> tuple[Image.Image, dict]:
    """Choose a light enhancement from a bounded sample, preserving original pixels.

    EXIF orientation is applied during decoding. No unmeasured 90-degree rotation
    or heavy threshold/deskew is guessed on every page. Explicit difficult-page
    settings remain available; accuracy of the automatic thresholds needs field
    evaluation rather than an invented accuracy guarantee.
    """
    bounded = image.copy()
    bounded.thumbnail((4000, 4000))
    chosen = mode
    if mode == "normal":
        sample = bounded.copy()
        sample.thumbnail((256, 256))
        pixels = np.asarray(sample.convert("RGB"))
        gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
        brightness = float(gray.mean())
        contrast = float(np.percentile(gray, 95) - np.percentile(gray, 5))
        yellow = float(pixels[:, :, :2].mean() - pixels[:, :, 2].mean())
        if brightness < 85:
            chosen = "dark"
        elif yellow > 25:
            chosen = "yellowed"
        elif 5 < contrast < 65:
            chosen = "faded"
        sample.close()
    processed = preprocess_image(bounded, chosen)
    bounded.close()
    return processed, {"mode": chosen, "orientation": "EXIF_ORIGINAL", "size": list(processed.size)}

def rotate_image(pil_img: Image.Image, angle_cw: int = 90) -> Image.Image:
    """Rotate image clockwise by *angle_cw* degrees (e.g. 90, 180, 270)."""
    if pil_img is None:
        raise ValueError("rotate_image received None.")
    return pil_img.rotate(-angle_cw, expand=True)


def deskew_image(pil_img: Image.Image, max_angle: float = 15.0) -> tuple[Image.Image, float]:
    """
    Detect and correct small document tilt (within ±*max_angle* degrees)
    using horizontal text-line orientation via OpenCV minAreaRect on dark text pixels.
    Returns (corrected_image, applied_angle_deg).
    """
    if pil_img is None:
        raise ValueError("deskew_image received None.")

    rgb = np.array(pil_img.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    _, thresh = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    # Dilate horizontally to connect characters into text lines
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 3))
    dilated = cv2.dilate(thresh, kernel, iterations=1)
    coords = cv2.findNonZero(dilated)
    if coords is None or len(coords) < 50:
        return pil_img.copy(), 0.0

    rect = cv2.minAreaRect(coords)
    angle = float(rect[-1])
    if angle < -45.0:
        angle = 90.0 + angle
    elif angle > 45.0:
        angle = angle - 90.0

    # Ignore negligible jitter (< 0.4 deg) or extreme false angles (> max_angle)
    if abs(angle) < 0.4 or abs(angle) > max_angle:
        return pil_img.copy(), 0.0

    h, w = rgb.shape[:2]
    center = (w / 2.0, h / 2.0)
    mat = cv2.getRotationMatrix2D(center, angle, 1.0)
    rotated = cv2.warpAffine(
        rgb,
        mat,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return Image.fromarray(rotated).convert("RGB"), round(angle, 2)


def crop_image_margins(
    pil_img: Image.Image,
    left_pct: int = 0,
    right_pct: int = 0,
    top_pct: int = 0,
    bottom_pct: int = 0,
) -> Image.Image:
    """
    Crop percentage margins from each edge of *pil_img*, safely clamping so
    at least 20% of width and height always remain.
    """
    if pil_img is None:
        raise ValueError("crop_image_margins received None.")
    w, h = pil_img.size
    lp = max(0, min(40, int(left_pct)))
    rp = max(0, min(40, int(right_pct)))
    tp = max(0, min(40, int(top_pct)))
    bp = max(0, min(40, int(bottom_pct)))
    if lp + rp >= 80:
        rp = max(0, 79 - lp)
    if tp + bp >= 80:
        bp = max(0, 79 - tp)

    x0 = int(round(w * lp / 100.0))
    x1 = max(x0 + 10, int(round(w * (100 - rp) / 100.0)))
    y0 = int(round(h * tp / 100.0))
    y1 = max(y0 + 10, int(round(h * (100 - bp) / 100.0)))
    return pil_img.crop((x0, y0, x1, y1))


def resize_for_display(pil_img: Image.Image, max_width: int = 800) -> Image.Image:
    """Resize image proportionally for UI preview (does NOT affect OCR input)."""
    w, h = pil_img.size
    if w <= max_width:
        return pil_img
    ratio = max_width / w
    return pil_img.resize((max_width, int(h * ratio)), Image.LANCZOS)
