from types import SimpleNamespace
from unittest.mock import Mock, patch
import pytest
from PIL import Image
from modules import ocr_engine as ocr


def test_rapidocr_uses_local_models_cpu_threads_and_no_classifier(tmp_path, monkeypatch):
    det = tmp_path / "det.onnx"
    rec = tmp_path / "rec.onnx"
    det.write_bytes(b"model")
    rec.write_bytes(b"model")
    monkeypatch.setenv("RAPIDOCR_DET_MODEL_PATH", str(det))
    monkeypatch.setenv("RAPIDOCR_REC_MODEL_PATH", str(rec))
    monkeypatch.setenv("OCR_CPU_THREADS", "2")
    monkeypatch.setenv("OCR_ALLOW_DOWNLOAD", "false")
    factory = Mock()
    with patch.dict(
        "sys.modules",
        {
            "rapidocr": SimpleNamespace(
                RapidOCR=factory,
                OCRVersion=lambda value: value,
                ModelType=lambda value: value,
                LangRec=lambda value: value,
            ),
            "onnxruntime": SimpleNamespace(disable_telemetry_events=Mock()),
        },
    ):
        info = ocr._load_rapidocr()
    params = factory.call_args.kwargs["params"]
    assert params["Det.model_path"] == str(det) and params["Rec.model_path"] == str(rec)
    assert params["EngineConfig.onnxruntime.use_cuda"] is False
    assert params["EngineConfig.onnxruntime.intra_op_num_threads"] == 2
    assert params["Global.use_cls"] is False and info["engine"] == "rapidocr"


def test_rapidocr_offline_missing_files_never_initializes_network(monkeypatch):
    monkeypatch.setenv("RAPIDOCR_DET_MODEL_PATH", "")
    monkeypatch.setenv("RAPIDOCR_REC_MODEL_PATH", "")
    monkeypatch.setenv("OCR_ALLOW_DOWNLOAD", "false")
    with pytest.raises(RuntimeError, match="lokal"):
        ocr._load_rapidocr()


def test_rapidocr_keeps_lines_and_reports_actual_engine():
    model = Mock(
        return_value=SimpleNamespace(
            txts=["Nama Perusahaan: PT UJI", "alamat lemah", "Alamat Kantor Perusahaan: Jl. Test"],
            scores=[0.99, 0.1, 0.97],
        )
    )
    with patch.object(ocr, "get_ocr_engine", return_value={"engine": "rapidocr", "model": model}):
        text, engine = ocr.run_ocr_with_metadata(Image.new("RGB", (64, 64)))
    assert engine == "RapidOCR" and text == "Nama Perusahaan: PT UJI\nAlamat Kantor Perusahaan: Jl. Test"


def test_rapidocr_is_primary_when_configured(monkeypatch):
    monkeypatch.setenv("OCR_ENGINE", "rapidocr")
    ocr.get_ocr_engine.clear()
    with (
        patch.object(ocr, "_load_rapidocr", return_value={"engine": "rapidocr"}) as rapid,
        patch.object(ocr, "_load_paddle") as paddle,
    ):
        assert ocr.get_ocr_engine()["engine"] == "rapidocr"
    rapid.assert_called_once()
    paddle.assert_not_called()
    ocr.get_ocr_engine.clear()
