"""OCR fallback and offline model loading contracts using synthetic arrays."""

import os
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image
import pytest

from modules import ocr_engine as ocr


def test_empty_paddle_returns_empty_text_without_loading_another_engine():
    info = {"engine": "paddle", "api": "v3", "model": Mock()}
    with (
        patch.object(ocr, "get_ocr_engine", return_value=info),
        patch.object(ocr, "_run_paddle", return_value=""),
        patch.object(ocr, "_load_rapidocr") as rapid,
    ):
        assert ocr.run_ocr_with_metadata(Image.new("RGB", (10, 10))) == ("", "PaddleOCR")
        rapid.assert_not_called()


def test_paddle_failure_is_safe_and_never_loads_another_engine():
    with (
        patch.object(ocr, "get_ocr_engine", return_value={"engine": "paddle", "model": Mock()}),
        patch.object(ocr, "_run_paddle", side_effect=RuntimeError("private OCR")),
        patch.object(ocr, "_load_rapidocr") as rapid,
    ):
        with pytest.raises(RuntimeError, match="Teks belum") as caught:
            ocr.run_ocr(Image.new("RGB", (10, 10)))
        assert "private OCR" not in str(caught.value)
        rapid.assert_not_called()


def test_paddle_offline_requires_explicit_local_models():
    with patch.dict(os.environ, {}, clear=True):
        with pytest.raises(RuntimeError, match="lokal"):
            ocr._load_paddle()


def test_paddle_v3_uses_local_directories_without_optional_models():
    captured = {}

    class Paddle:
        def __init__(self, text_detection_model_dir=None, text_recognition_model_dir=None, **kwargs):
            captured.update(kwargs, det=text_detection_model_dir, rec=text_recognition_model_dir)

    with tempfile.TemporaryDirectory() as directory:
        with (
            patch.dict(
                os.environ, {"OCR_DET_MODEL_DIR": directory, "OCR_REC_MODEL_DIR": directory}, clear=True
            ),
            patch.dict("sys.modules", {"paddleocr": SimpleNamespace(PaddleOCR=Paddle)}),
        ):
            info = ocr._load_paddle()
            assert info["api"] == "v3"
            assert captured["det"] == directory
            assert captured["use_doc_orientation_classify"] is False
            assert captured["use_doc_unwarping"] is False
            assert captured["use_textline_orientation"] is False


def test_total_failure_redacts_details():
    with patch.object(ocr, "get_ocr_engine", side_effect=RuntimeError("secret")):
        with pytest.raises(RuntimeError) as caught:
            ocr.run_ocr(Image.new("RGB", (10, 10)))
        assert "secret" not in str(caught.value)


def test_paddle_v3_preserves_lines_and_filters_low_scores():
    model = Mock()
    model.predict.return_value = [
        {"rec_texts": ["Nama Perusahaan:", "PT A", "bad"], "rec_scores": [0.99, 0.9, 0.1]}
    ]
    assert ocr._run_paddle(model, np.zeros((2, 2, 3)), "v3") == "Nama Perusahaan:\nPT A"
    model.predict.return_value = None
    assert ocr._run_paddle(model, np.zeros((2, 2, 3)), "v3") == ""


def test_paddle_v2_preserves_lines_handles_empty_and_malformed():
    model = Mock()
    model.ocr.return_value = [None, [[None, ("PT A", 0.9)], [None, ("ignore", 0.2)], []]]
    assert ocr._run_paddle(model, np.zeros((2, 2, 3)), "v2") == "PT A"
    model.ocr.return_value = None
    assert ocr._run_paddle(model, np.zeros((2, 2, 3)), "v2") == ""


def test_primary_paddle_returns_actual_engine():
    with (
        patch.object(ocr, "get_ocr_engine", return_value={"engine": "paddle", "api": "v3", "model": Mock()}),
        patch.object(ocr, "_run_paddle", return_value="PT A"),
    ):
        assert ocr.run_ocr_with_metadata(Image.new("RGB", (10, 10))) == ("PT A", "PaddleOCR")


def test_failed_selected_engine_does_not_import_a_second_backend(monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "rapidocr")
    ocr.get_ocr_engine.clear()
    with (
        patch.object(ocr, "_load_rapidocr", side_effect=RuntimeError("private")),
        patch.object(ocr, "_load_paddle") as paddle,
    ):
        with pytest.raises(RuntimeError, match="lokal") as caught:
            ocr.get_ocr_engine()
        assert "private" not in str(caught.value)
        paddle.assert_not_called()
    ocr.get_ocr_engine.clear()


def test_status_only_checks_selected_backend(monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "rapidocr")
    with patch.object(ocr.importlib.util, "find_spec", return_value=None) as probe:
        assert ocr.peek_available_ocr_engine() == "Tidak Tersedia"
        assert [call.args[0] for call in probe.call_args_list] == ["rapidocr"]


def test_unknown_engine_never_loads_models(monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "unknown")
    ocr.get_ocr_engine.clear()
    with patch.object(ocr, "_load_rapidocr") as rapid, patch.object(ocr, "_load_paddle") as paddle:
        with pytest.raises(RuntimeError):
            ocr.get_ocr_engine()
        rapid.assert_not_called()
        paddle.assert_not_called()
    ocr.get_ocr_engine.clear()


def test_paddle_v2_local_loading():
    captured = {}

    class LegacyPaddle:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    with tempfile.TemporaryDirectory() as directory:
        with (
            patch.dict(
                os.environ, {"OCR_DET_MODEL_DIR": directory, "OCR_REC_MODEL_DIR": directory}, clear=True
            ),
            patch.dict("sys.modules", {"paddleocr": SimpleNamespace(PaddleOCR=LegacyPaddle)}),
        ):
            assert ocr._load_paddle()["api"] == "v2"
            assert captured["det_model_dir"] == directory
            assert captured["use_angle_cls"] is False
