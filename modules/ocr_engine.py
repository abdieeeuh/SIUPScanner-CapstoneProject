"""Cached RapidOCR production reader and explicit PaddleOCR research backend."""

from __future__ import annotations

import importlib.util
import inspect
import os
from pathlib import Path
from threading import RLock

import numpy as np
import streamlit as st
from PIL import Image
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

_OCR_LOCK = RLock()


def _allow_download() -> bool:
    return os.getenv("OCR_ALLOW_DOWNLOAD", "false").lower() in {"true", "1", "yes"}


def peek_available_ocr_engine() -> str:
    """Probe only the configured package; never import a second OCR backend."""
    selected = os.getenv("OCR_ENGINE", "rapidocr").lower()
    if selected == "rapidocr":
        return "RapidOCR" if importlib.util.find_spec("rapidocr") is not None else "Tidak Tersedia"
    if selected == "paddle":
        installed = (
            importlib.util.find_spec("paddleocr") is not None
            and importlib.util.find_spec("paddle") is not None
        )
        return "PaddleOCR" if installed else "Tidak Tersedia"
    return "Tidak Tersedia"


def _load_rapidocr() -> dict:
    det = os.getenv("RAPIDOCR_DET_MODEL_PATH", "")
    rec = os.getenv("RAPIDOCR_REC_MODEL_PATH", "")
    if not _allow_download() and not (det and rec and Path(det).is_file() and Path(rec).is_file()):
        raise RuntimeError(
            "Model RapidOCR lokal belum dipasang. Konfigurasikan dua file ONNX sebelum operasi offline."
        )
    threads = int(os.getenv("OCR_CPU_THREADS", "2"))
    if not 1 <= threads <= 128:
        raise RuntimeError("Jumlah thread OCR tidak valid.")
    from rapidocr import RapidOCR, OCRVersion, ModelType, LangRec
    import onnxruntime

    onnxruntime.disable_telemetry_events()
    version = OCRVersion(os.getenv("RAPIDOCR_MODEL_VERSION", "PP-OCRv5"))
    model_type = ModelType(os.getenv("RAPIDOCR_MODEL_TYPE", "mobile"))
    params = {
        "Global.use_cls": False,
        "Global.log_level": "warning",
        "Global.model_root_dir": str(Path(os.getenv("RAPIDOCR_MODEL_DIR", ".local/rapid_models")).resolve()),
        "Det.ocr_version": version,
        "Rec.ocr_version": version,
        "Det.model_type": model_type,
        "Rec.model_type": model_type,
        "Rec.lang_type": LangRec(os.getenv("RAPIDOCR_REC_LANG", "en")),
        "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "EngineConfig.onnxruntime.use_cuda": False,
    }
    if det:
        params["Det.model_path"] = str(Path(det).resolve())
    if rec:
        params["Rec.model_path"] = str(Path(rec).resolve())
    return {"engine": "rapidocr", "label": "RapidOCR", "api": "v3", "model": RapidOCR(params=params)}


def _run_rapidocr(model, image: Image.Image) -> str:
    result = model(image)
    texts = getattr(result, "txts", None)
    scores = getattr(result, "scores", None)
    if texts is None:
        return ""
    return "\n".join(
        str(text).strip()
        for index, text in enumerate(texts)
        if str(text).strip() and (scores is None or float(scores[index]) > 0.3)
    )


def _load_paddle() -> dict:
    det = os.getenv("OCR_DET_MODEL_DIR", "")
    rec = os.getenv("OCR_REC_MODEL_DIR", "")
    local_models = bool(det and rec and Path(det).is_dir() and Path(rec).is_dir())
    if not _allow_download() and not local_models:
        raise RuntimeError("Model PaddleOCR lokal belum dikonfigurasi.")
    # This only disables the model source connectivity probe. Explicit directories
    # below prevent automatic model downloads when OCR_ALLOW_DOWNLOAD=false.
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    from paddleocr import PaddleOCR

    params = inspect.signature(PaddleOCR.__init__).parameters
    if "text_detection_model_dir" in params or "use_textline_orientation" in params:
        kwargs = {
            "lang": "en",
            "device": "cpu",
            "use_doc_orientation_classify": False,
            "use_doc_unwarping": False,
            "use_textline_orientation": False,
        }
        kwargs["cpu_threads"] = int(os.getenv("OCR_CPU_THREADS", "2"))
        if os.getenv("OCR_DET_MODEL_NAME"):
            kwargs["text_detection_model_name"] = os.environ["OCR_DET_MODEL_NAME"]
        if os.getenv("OCR_REC_MODEL_NAME"):
            kwargs["text_recognition_model_name"] = os.environ["OCR_REC_MODEL_NAME"]
        if os.getenv("OCR_ENABLE_MKLDNN", "false").lower() == "false":
            kwargs["enable_mkldnn"] = False
        if local_models:
            kwargs = {**kwargs, "text_detection_model_dir": det, "text_recognition_model_dir": rec}
        return {"engine": "paddle", "label": "PaddleOCR", "api": "v3", "model": PaddleOCR(**kwargs)}
    kwargs = {"use_angle_cls": False, "lang": "en", "use_gpu": False, "show_log": False}
    if local_models:
        kwargs = {**kwargs, "det_model_dir": det, "rec_model_dir": rec}
    return {"engine": "paddle", "label": "PaddleOCR", "api": "v2", "model": PaddleOCR(**kwargs)}


@st.cache_resource(show_spinner="Memuat pembaca dokumen lokal...")
def get_ocr_engine() -> dict:
    """Load exactly one selected engine, once per worker process."""
    try:
        selected = os.getenv("OCR_ENGINE", "rapidocr").lower()
        if selected == "rapidocr":
            return _load_rapidocr()
        if selected == "paddle":
            return _load_paddle()
        raise ValueError("OCR engine tidak dikenal.")
    except Exception as exc:
        raise RuntimeError(
            "Pembaca dokumen lokal belum tersedia. Pasang model OCR lokal atau gunakan input manual."
        ) from exc


def run_ocr_with_metadata(pil_img: Image.Image) -> tuple[str, str]:
    """Return actual engine/text; empty text lets hybrid extraction try vision."""
    try:
        with _OCR_LOCK:
            info = get_ocr_engine()
            if info["engine"] == "rapidocr":
                return _run_rapidocr(info["model"], pil_img), "RapidOCR"
            if info["engine"] == "paddle":
                array = np.array(pil_img.convert("RGB"))
                return _run_paddle(info["model"], array, api=info.get("api", "v2")), "PaddleOCR"
            raise ValueError("OCR engine tidak dikenal.")
    except Exception as exc:
        raise RuntimeError(
            "Teks belum dapat dibaca. Coba gambar lain, pembacaan langsung AI, atau isi manual."
        ) from exc


def run_ocr(pil_img: Image.Image) -> str:
    """Compatible text-only API; no secondary OCR model is loaded on failure."""
    text, _ = run_ocr_with_metadata(pil_img)
    return text


def _run_paddle(model, img_arr: np.ndarray, api: str = "v2") -> str:
    """Extract text using PaddleOCR (supports v3 predict() and v2 ocr())."""
    lines: list[str] = []

    if api == "v3" and hasattr(model, "predict"):
        result = model.predict(img_arr)
        if result is None:
            return ""
        for res in result:
            rec_texts = res.get("rec_texts", []) if isinstance(res, dict) else getattr(res, "rec_texts", [])
            rec_scores = (
                res.get("rec_scores", []) if isinstance(res, dict) else getattr(res, "rec_scores", [])
            )
            if rec_texts is not None and len(rec_texts) > 0:
                for idx, txt in enumerate(rec_texts):
                    conf = rec_scores[idx] if idx < len(rec_scores) else 1.0
                    if conf > 0.3 and str(txt).strip():
                        lines.append(str(txt).strip())
        return "\n".join(lines)

    # v2 fallback
    result = model.ocr(img_arr, cls=True)
    if result is None:
        return ""
    for page in result:
        if page is None:
            continue
        for item in page:
            try:
                text, conf = item[1]
                if conf > 0.3:
                    lines.append(text.strip())
            except (IndexError, TypeError):
                continue
    return "\n".join(lines)
