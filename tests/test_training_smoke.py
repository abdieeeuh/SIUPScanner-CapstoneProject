"""Privacy and manifest validation; no live AI/network work in unit tests."""

import json
import pytest
from PIL import Image
from benchmarks.training_smoke import discover_images, load_manifest, run_evaluation


@pytest.fixture(autouse=True)
def local_ocr(monkeypatch):
    from unittest.mock import Mock

    reader = Mock(return_value=("Nama Perusahaan: PT TEST\nAlamat Perusahaan: Jl. Test No. 1", "RapidOCR"))
    monkeypatch.setattr("modules.ocr_engine.run_ocr_with_metadata", reader)
    return reader


def make_image(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 80), "white").save(path)


def manifest(tmp_path, samples=None):
    source = tmp_path / "documents"
    source.mkdir()
    make_image(source / "one.jpeg")
    data = {
        "approved_for_local_testing": True,
        "split": "development_smoke",
        "source_directory": str(source),
        "evaluation_unit": "source_image",
        "samples": samples
        or [
            {
                "id": "sample-001",
                "pages": ["one.jpeg"],
                "reference": {
                    "nama_perusahaan": {"value": "PT TEST", "scorable": True},
                    "alamat": {"value": None, "scorable": False},
                },
            }
        ],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data))
    return path, data


def test_discover_ignores_appledouble_and_unsupported(tmp_path):
    make_image(tmp_path / "valid.jpeg")
    make_image(tmp_path / "__MACOSX" / "other.jpeg")
    (tmp_path / "._valid.jpeg").write_bytes(b"AppleDouble")
    (tmp_path / "notes.txt").write_text("text")
    assert [p.name for p in discover_images(tmp_path)] == ["valid.jpeg"]


def test_manifest_requires_permission_and_complete_references(tmp_path):
    path, data = manifest(tmp_path)
    assert load_manifest(path)["samples"][0]["id"] == "sample-001"
    data["approved_for_local_testing"] = False
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="izin"):
        load_manifest(path)
    data["approved_for_local_testing"] = True
    data["samples"][0]["reference"].pop("alamat")
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="referensi"):
        load_manifest(path)


@pytest.mark.parametrize("name", ["../outside.jpeg", "__MACOSX/one.jpeg", "._one.jpeg", "one.txt"])
def test_manifest_rejects_unsafe_or_unsupported_page(tmp_path, name):
    path, data = manifest(tmp_path)
    data["samples"][0]["pages"] = [name]
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_manifest(path)


def test_ambiguous_reference_not_scored_and_output_private(tmp_path):
    path, _ = manifest(tmp_path)

    class Client:
        def health_check(self):
            return {"available": True, "model": "gemma4:e4b", "digest": "test-digest"}

    def extract(text, mode, client):
        return {"uraian_informasi": "PT TEST", "alamat": "Test uncertain"}, {
            "method": "ocr_gemma",
            "duration_seconds": 0.1,
            "warnings": [],
            "original_ai_output": [],
        }

    output = tmp_path / "private" / "result.json"
    result = run_evaluation(path, output, modes=["ocr"], client=Client(), extractor=extract)
    row = result["measurements"][0]
    assert row["fields"]["nama_perusahaan"]["normalized_match"]
    assert row["fields"]["alamat"]["scored"] is False
    assert output.stat().st_mode & 0o777 == 0o600
    assert result["summary"]["ocr"]["scored_fields"] == 1


def fake_client():
    class Client:
        def health_check(self):
            return {"available": True, "model": "gemma4:e4b", "digest": "test-digest"}

    return Client()


def test_resume_never_repeats_completed_inference_and_rejects_changed_source(tmp_path):
    path, _ = manifest(tmp_path)
    calls = []

    def extract(text, mode, client):
        calls.append(mode)
        return {"uraian_informasi": "PT TEST", "alamat": ""}, {"method": "ocr_gemma", "warnings": []}

    output = tmp_path / "results.json"
    run_evaluation(path, output, ["ocr"], client=fake_client(), extractor=extract)
    run_evaluation(path, output, ["ocr"], client=fake_client(), extractor=extract)
    assert calls == ["ocr"]
    Image.new("RGB", (64, 80), "black").save(tmp_path / "documents" / "one.jpeg")
    with pytest.raises(ValueError, match="berubah"):
        run_evaluation(path, output, ["ocr"], client=fake_client(), extractor=extract)


def test_only_ocr_records_real_engine_and_partial_metrics(tmp_path, monkeypatch):
    path, _ = manifest(tmp_path)
    monkeypatch.setattr(
        "modules.ocr_engine.run_ocr_with_metadata", lambda image: ("OCR supplied locally", "RapidOCR")
    )

    def extract(text, mode, client):
        actual = "ocr_gemma"
        return {"uraian_informasi": "PT TEST", "alamat": ""}, {"method": actual, "warnings": []}

    progress = []
    result = run_evaluation(
        path, tmp_path / "result.json", client=fake_client(), extractor=extract, progress=progress.append
    )
    assert len(progress) == 1
    assert all(r["approach_available"] for r in result["measurements"])
    assert result["ocr"]["sample-001"]["engines"] == ["RapidOCR"]
    assert all(r["fields"]["alamat"]["scored"] is False for r in result["measurements"])


def test_ocr_failure_is_unavailable_without_any_other_method(tmp_path, monkeypatch):
    path, _ = manifest(tmp_path)

    def fail(image):
        raise RuntimeError("Sensitive details are not copied")

    monkeypatch.setattr("modules.ocr_engine.run_ocr_with_metadata", fail)

    def extract(text, mode, client):
        return {"uraian_informasi": "PT TEST", "alamat": ""}, {"method": "ocr_gemma", "warnings": []}

    result = run_evaluation(path, tmp_path / "r.json", ["ocr"], client=fake_client(), extractor=extract)
    assert [r["approach_available"] for r in result["measurements"]] == [False]
    assert result["ocr"]["sample-001"]["error_type"] == "RuntimeError"
    assert "Sensitive details" not in (tmp_path / "r.json").read_text()


def test_non_rapidocr_backend_is_unavailable(tmp_path, monkeypatch):
    path, _ = manifest(tmp_path)
    monkeypatch.setattr("modules.ocr_engine.run_ocr_with_metadata", lambda image: ("OCR", "PaddleOCR"))

    from unittest.mock import Mock

    extract = Mock()
    result = run_evaluation(path, tmp_path / "r.json", ["ocr"], client=fake_client(), extractor=extract)
    extract.assert_not_called()
    assert not result["measurements"][0]["approach_available"]


@pytest.mark.parametrize("modes", [["bad"], ["vision"], ["hybrid"], ["regex"], ["ocr", "ocr"], []])
def test_unknown_or_duplicate_methods_rejected(tmp_path, modes):
    path, _ = manifest(tmp_path)
    with pytest.raises(ValueError, match="metode"):
        run_evaluation(path, tmp_path / "r.json", modes, client=fake_client())


def test_manifest_duplicate_id_or_unreadable_reference_rejected(tmp_path):
    path, data = manifest(tmp_path)
    data["samples"].append(dict(data["samples"][0]))
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="unik"):
        load_manifest(path)
    data["samples"] = data["samples"][:1]
    data["samples"][0]["reference"]["nama_perusahaan"]["value"] = None
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="referensi"):
        load_manifest(path)


def test_resource_sampler_collects_observed_host_measurements():
    import time
    from benchmarks.training_smoke import ResourceSampler

    with ResourceSampler() as sampler:
        time.sleep(0.65)
    result = sampler.summary()
    assert result["host_cpu_percent_mean"] is not None
    assert result["host_available_memory_mib_min"] > 0


def test_rescoring_manual_reference_preserves_measured_outputs(tmp_path):
    from benchmarks.training_smoke import rescore_results

    path, data = manifest(tmp_path)

    def extract(text, mode, client):
        return {"uraian_informasi": "PT TEST", "alamat": "Readable address"}, {
            "method": "ocr_gemma",
            "warnings": [],
        }

    output = tmp_path / "r.json"
    original = run_evaluation(path, output, ["ocr"], client=fake_client(), extractor=extract)
    data["samples"][0]["reference"]["alamat"] = {"value": "Readable address", "scorable": True}
    path.write_text(json.dumps(data))
    result = rescore_results(path, output)
    assert result["measurements"][0]["inference_seconds"] == original["measurements"][0]["inference_seconds"]
    assert result["measurements"][0]["fields"]["alamat"]["exact_match"]
    assert result["reference_manifest_sha256"] != result["inference_manifest_sha256"]


def test_ocr_metadata_tracks_model_content_without_importing_engine(tmp_path, monkeypatch):
    from benchmarks.training_smoke import ocr_runtime_metadata

    det = tmp_path / "det.onnx"
    rec = tmp_path / "rec.onnx"
    det.write_bytes(b"detection")
    rec.write_bytes(b"recognition")
    monkeypatch.setenv("OCR_ENGINE", "rapidocr")
    monkeypatch.setenv("RAPIDOCR_DET_MODEL_PATH", str(det))
    monkeypatch.setenv("RAPIDOCR_REC_MODEL_PATH", str(rec))
    first = ocr_runtime_metadata()
    assert first["engine"] == "rapidocr" and first["model_version"] == "PP-OCRv5"
    assert first["model_sha256"]["det"] and first["model_sha256"]["rec"]
    rec.write_bytes(b"changed recognition weights")
    assert first["model_sha256"] != ocr_runtime_metadata()["model_sha256"]


def test_resuming_legacy_mode_measurement_never_relabels_or_repeats_it(tmp_path):
    path, _ = manifest(tmp_path)
    output = tmp_path / "r.json"

    def extract(text, mode, client):
        return {"uraian_informasi": "PT TEST", "alamat": ""}, {"method": "ocr_gemma", "warnings": []}

    original = run_evaluation(path, output, client=fake_client(), extractor=extract)
    original["measurements"][0]["requested_mode"] = "vision"
    output.write_text(json.dumps(original))
    before = output.read_bytes()
    with pytest.raises(ValueError, match="berubah|metode"):
        run_evaluation(path, output, client=fake_client(), extractor=extract)
    assert output.read_bytes() == before


def test_empty_ocr_does_not_invoke_gemma(tmp_path, monkeypatch):
    from unittest.mock import Mock

    path, _ = manifest(tmp_path)
    monkeypatch.setattr("modules.ocr_engine.run_ocr_with_metadata", lambda image: ("  ", "RapidOCR"))
    extract = Mock()
    result = run_evaluation(path, tmp_path / "r.json", client=fake_client(), extractor=extract)
    extract.assert_not_called()
    assert result["measurements"][0]["actual_method"] == "manual"
    assert result["measurements"][0]["approach_available"] is False


def test_legacy_backend_manifest_is_rejected_before_any_model_access(tmp_path):
    from unittest.mock import Mock

    path, data = manifest(tmp_path)
    data["ocr_engine"] = "PaddleOCR"
    path.write_text(json.dumps(data))
    client = Mock()
    with pytest.raises(ValueError, match="RapidOCR"):
        run_evaluation(path, tmp_path / "r.json", client=client)
    client.health_check.assert_not_called()


def test_backend_metadata_cannot_report_a_different_reader(monkeypatch):
    from benchmarks.training_smoke import ocr_runtime_metadata

    monkeypatch.setenv("OCR_ENGINE", "paddle")
    with pytest.raises(ValueError, match="RapidOCR"):
        ocr_runtime_metadata()


def test_resume_does_not_repeat_image_preprocessing_or_ocr(tmp_path, monkeypatch, local_ocr):
    from unittest.mock import Mock

    path, _ = manifest(tmp_path)

    def extract(text, mode, client):
        return {"uraian_informasi": "PT TEST", "alamat": ""}, {"method": "ocr_gemma", "warnings": []}

    output = tmp_path / "r.json"
    run_evaluation(path, output, client=fake_client(), extractor=extract)
    before = local_ocr.call_count
    load = Mock(side_effect=AssertionError("Completed document should not be decoded again"))
    monkeypatch.setattr("modules.preprocessor.load_document_pages", load)
    run_evaluation(path, output, client=fake_client(), extractor=extract)
    assert local_ocr.call_count == before == 1
    load.assert_not_called()


def test_smoke_failed_jobs_remain_in_scorable_and_completion_denominators(tmp_path, monkeypatch):
    path, data = manifest(tmp_path)
    data["samples"].append({**data["samples"][0], "id": "sample-002"})
    path.write_text(json.dumps(data))
    calls = []

    def extract(text, mode, client):
        calls.append(True)
        if len(calls) == 2:
            raise TimeoutError("PRIVATE VALUE")
        return {"uraian_informasi": "PT TEST", "alamat": "Jl. Test"}, {"method": "ocr_gemma"}

    result = run_evaluation(path, tmp_path / "r.json", client=fake_client(), extractor=extract)
    summary = result["summary"]["ocr"]
    assert summary["available_samples"] == 1
    assert summary["scored_fields"] == 2
    assert summary["company_overall_exact_match_rate"] == 0.5
    assert summary["processing_availability_rate"] == 0.5
    assert summary["field_completion_rate"] == 0.5
    assert result["measurements"][1]["processing_status"] == "FAILED"
    assert "PRIVATE VALUE" not in json.dumps(result)


@pytest.mark.parametrize(
    "change",
    [
        {"samples": [None]},
        {"samples": "bad"},
        {"source_directory": None},
        {"samples": [{"id": "x", "pages": "one.jpeg"}]},
    ],
)
def test_smoke_malformed_manifest_never_accesses_model(tmp_path, change):
    from unittest.mock import Mock

    path, data = manifest(tmp_path)
    data.update(change)
    path.write_text(json.dumps(data))
    client = Mock()
    with pytest.raises(ValueError):
        run_evaluation(path, tmp_path / "r.json", client=client)
    client.health_check.assert_not_called()
