"""Research evaluator contracts using synthetic images and mocked local inference.

No result from this file is reported as an actual model benchmark.
"""

import json
from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from benchmarks import evaluate
from config.settings import AISettings


def manifest_file(tmp_path, **changes):
    Image.new("RGB", (64, 80), "white").save(tmp_path / "one.png")
    Image.new("RGB", (64, 80), "gray").save(tmp_path / "two.png")
    data = {
        "approved_for_research": True,
        "split": "test",
        "preprocessing": "normal",
        "hardware_notes": "Synthetic evaluator fixture, not deployment measurement",
        "documents": [
            {
                "id": "hardfile-synthetic",
                "pages": ["one.png", "two.png"],
                "ground_truth": {"nama_perusahaan": "PT TEST", "alamat": "Jl. Test No. 1"},
                "manual_workflow_seconds": 60,
                "assisted_workflow_seconds": 20,
            }
        ],
    }
    data.update(changes)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data))
    return path, data


@pytest.fixture
def local_boundaries(monkeypatch):
    client = SimpleNamespace(
        health_check=Mock(return_value={"available": True, "model": "gemma4:e4b", "digest": "synthetic"})
    )
    monkeypatch.setattr("modules.ai_client.get_ai_client", lambda: client)
    monkeypatch.setattr("config.settings.get_settings", lambda: AISettings())
    monkeypatch.setattr(
        "modules.ocr_engine.get_ocr_engine", lambda: {"engine": "rapidocr", "label": "RapidOCR"}
    )
    ocr = Mock(side_effect=[("Nama Perusahaan: PT TEST", "RapidOCR"), ("Alamat: Jl. Test No. 1", "RapidOCR")])
    monkeypatch.setattr("modules.ocr_engine.run_ocr_with_metadata", ocr)
    prep = Mock(side_effect=lambda image, mode: image.copy())
    monkeypatch.setattr("modules.preprocessor.preprocess_image", prep)
    extract = Mock(
        side_effect=lambda text, mode: (
            {"uraian_informasi": "PT. TEST", "alamat": "Jl. Test No. 1"},
            {
                "method": "ocr_gemma",
                "warnings": [],
            },
        )
    )
    monkeypatch.setattr("modules.extractor.extract_document", extract)
    return client, ocr, prep, extract


def test_evaluator_groups_pages_preserves_mode_metadata_and_scores_observations(tmp_path, local_boundaries):
    path, _ = manifest_file(tmp_path)
    client, ocr, prep, extract = local_boundaries
    result = evaluate.evaluate_manifest(path)
    rows = result["measurements"]
    assert len(rows) == 1 and all(row["approach_available"] for row in rows)
    assert [row["requested_mode"] for row in rows] == ["ocr"]
    assert ocr.call_count == prep.call_count == 2
    for call in extract.call_args_list:
        assert len(call.args) == 1 and call.kwargs == {"mode": "ocr"}
        assert "Nama Perusahaan" in call.args[0] and "Alamat:" in call.args[0]
    assert rows[0]["company"]["exact_match"] is False
    assert rows[0]["company"]["normalized_match"] is True
    assert rows[0]["address"]["word_error_rate"] == 0
    assert rows[0]["efficiency_percent"] == pytest.approx(200 / 3)
    assert rows[0]["preprocessing"] == "normal"
    assert rows[0]["ocr_engine"] == "RapidOCR"
    assert rows[0]["document_processing_seconds"] >= rows[0]["inference_and_validation_seconds"] >= 0
    assert result["summary"]["ocr"]["available_documents"] == 1
    assert result["summary"]["ocr"]["company_normalized_match_rate"] == 1
    assert result["summary"]["ocr"]["hallucination_rate"] is None
    assert result["summary"]["ocr"]["human_correction_rate"] is None
    client.health_check.assert_called_once()


@pytest.mark.parametrize(
    "change,fragment",
    [
        ({"approved_for_research": False}, "izin"),
        ({"split": "training"}, "development"),
    ],
)
def test_evaluator_requires_real_permission_and_explicit_split(tmp_path, monkeypatch, change, fragment):
    path, _ = manifest_file(tmp_path, **change)
    client = Mock()
    monkeypatch.setattr("modules.ai_client.get_ai_client", client)
    with pytest.raises(ValueError, match=fragment):
        evaluate.evaluate_manifest(path)
    client.assert_not_called()


def test_each_physical_hardfile_needs_pages(tmp_path, local_boundaries):
    path, data = manifest_file(tmp_path)
    data["documents"][0]["pages"] = []
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="satu halaman"):
        evaluate.evaluate_manifest(path)


@pytest.mark.parametrize("failure", ["ocr-error", "different-backend", "runtime-fallback"])
def test_unavailable_ocr_never_dispatches_another_extraction_method(
    tmp_path, monkeypatch, local_boundaries, failure
):
    path, _ = manifest_file(tmp_path)
    _, ocr, prep, extract = local_boundaries
    if failure == "ocr-error":
        ocr.side_effect = RuntimeError("PRIVATE ARCHIVE TEXT")
    elif failure == "different-backend":
        monkeypatch.setattr(
            "modules.ocr_engine.get_ocr_engine", lambda: {"engine": "paddle", "label": "PaddleOCR"}
        )
    else:
        ocr.side_effect = [("read text", "PaddleOCR"), ("more text", "PaddleOCR")]
    result = evaluate.evaluate_manifest(path)
    assert [row["approach_available"] for row in result["measurements"]] == [False]
    extract.assert_not_called()
    assert result["summary"]["ocr"]["available_documents"] == 0
    assert result["summary"]["ocr"]["company_exact_match_rate"] is None
    assert "PRIVATE ARCHIVE TEXT" not in json.dumps(result)
    if failure == "different-backend":
        prep.assert_not_called()


def test_model_fallback_is_not_counted_as_successful_gemma_experiment(
    tmp_path, monkeypatch, local_boundaries
):
    path, data = manifest_file(tmp_path)
    data["documents"][0].pop("manual_workflow_seconds")
    data["documents"][0].pop("assisted_workflow_seconds")
    path.write_text(json.dumps(data))
    monkeypatch.setattr(
        "modules.extractor.extract_document",
        lambda text, mode: (
            {"uraian_informasi": "", "alamat": ""},
            {"method": "manual"},
        ),
    )
    result = evaluate.evaluate_manifest(path)
    assert [row["approach_available"] for row in result["measurements"]] == [False]
    assert all(row["efficiency_percent"] is None for row in result["measurements"])
    assert result["summary"]["ocr"]["extraction_failure_rate"] is None
    assert result["summary"]["ocr"]["field_completion_rate"] is None


def test_empty_dataset_summary_does_not_invent_accuracy(tmp_path, local_boundaries):
    path, _ = manifest_file(tmp_path, documents=[])
    result = evaluate.evaluate_manifest(path)
    assert result["measurements"] == []
    for row in result["summary"].values():
        assert row["requested_documents"] == row["available_documents"] == 0
        assert row["field_completion_rate"] is None
        assert row["average_processing_seconds"] is None


def test_summary_excludes_unavailable_rows_from_denominators():
    perfect = evaluate.field_metrics("PT TEST", "PT TEST")
    wrong = evaluate.field_metrics("", "PT TEST")
    rows = [
        {
            "requested_mode": "ocr",
            "approach_available": True,
            "company": perfect,
            "address": wrong,
            "document_processing_seconds": 3,
        },
        {
            "requested_mode": "ocr",
            "approach_available": False,
            "company": wrong,
            "address": wrong,
            "document_processing_seconds": 999,
        },
    ]
    summary = evaluate.summarize(rows)["ocr"]
    assert summary["requested_documents"] == 2 and summary["available_documents"] == 1
    assert summary["company_exact_match_rate"] == 1
    assert summary["field_completion_rate"] == 0.5
    assert summary["average_processing_seconds"] == 3


@pytest.mark.filterwarnings("ignore:.*found in sys.modules.*:RuntimeWarning")
def test_evaluation_cli_writes_private_json_without_printing_result(
    tmp_path, monkeypatch, capsys, local_boundaries
):
    path, _ = manifest_file(tmp_path)
    output = tmp_path / "result.json"
    monkeypatch.setattr("sys.argv", ["evaluate", str(path), "--output", str(output)])
    runpy.run_module("benchmarks.evaluate", run_name="__main__")
    result = json.loads(output.read_text())
    assert len(result["measurements"]) == 1
    assert output.stat().st_mode & 0o777 == 0o600
    assert "PT. TEST" not in capsys.readouterr().out


def test_evaluation_cli_refuses_symlink_and_preserves_existing_target(tmp_path, monkeypatch):
    target = tmp_path / "unrelated-private-file"
    target.write_text("PRIVATE EXISTING CONTENT")
    destination = tmp_path / "result.json"
    destination.symlink_to(target)
    monkeypatch.setattr("sys.argv", ["evaluate", str(tmp_path / "unused.json"), "--output", str(destination)])
    monkeypatch.setattr(evaluate, "evaluate_manifest", lambda path: {"measurements": []})
    with pytest.raises(ValueError, match="simbolik|symlink"):
        evaluate.main()
    assert target.read_text() == "PRIVATE EXISTING CONTENT"
    assert destination.is_symlink()


def test_cli_replaces_output_from_private_staging_instead_of_truncating_shared_inode(tmp_path, monkeypatch):
    import os
    from benchmarks import training_smoke

    unrelated = tmp_path / "other-file"
    unrelated.write_text("PRIVATE EXISTING CONTENT")
    output = tmp_path / "result.json"
    os.link(unrelated, output)
    observed = []
    replace = os.replace

    def private_replace(source, target):
        observed.append(Path(source).stat().st_mode & 0o777)
        assert Path(source).stat().st_mode & 0o777 == 0o600
        return replace(source, target)

    monkeypatch.setattr(training_smoke.os, "replace", private_replace)
    monkeypatch.setattr(evaluate, "evaluate_manifest", lambda path: {"measurements": [], "fixture": True})
    monkeypatch.setattr("sys.argv", ["evaluate", str(tmp_path / "unused.json"), "--output", str(output)])
    evaluate.main()
    assert observed == [0o600]
    assert json.loads(output.read_text())["fixture"] is True
    assert unrelated.read_text() == "PRIVATE EXISTING CONTENT"
    assert output.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("approval", ["false", "true", 1])
def test_approval_is_boolean_true_not_a_truthy_string_or_number(tmp_path, local_boundaries, approval):
    path, _ = manifest_file(tmp_path, approved_for_research=approval)
    with pytest.raises(ValueError, match="approved_for_research"):
        evaluate.evaluate_manifest(path)
    local_boundaries[0].health_check.assert_not_called()


def test_empty_ocr_does_not_send_images_or_infer_an_alternate_method(tmp_path, local_boundaries):
    path, _ = manifest_file(tmp_path)
    _, ocr, _, extract = local_boundaries
    ocr.side_effect = [("  ", "RapidOCR"), ("", "RapidOCR")]
    result = evaluate.evaluate_manifest(path)
    extract.assert_not_called()
    assert len(result["measurements"]) == 1
    assert result["measurements"][0]["approach_available"] is False
    assert result["measurements"][0]["actual_method"] == "manual"
