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
    assert result["summary"]["ocr"]["extraction_failure_rate"] == 1
    assert result["summary"]["ocr"]["field_completion_rate"] == 0


def test_empty_dataset_summary_does_not_invent_accuracy(tmp_path, local_boundaries):
    path, _ = manifest_file(tmp_path, documents=[])
    with pytest.raises(ValueError, match="kosong"):
        evaluate.evaluate_manifest(path)
    local_boundaries[0].health_check.assert_not_called()
    for row in evaluate.summarize([]).values():
        assert row["requested_documents"] == row["available_documents"] == 0
        assert row["field_completion_rate"] is None
        assert row["average_processing_seconds"] is None


def test_summary_separates_conditional_accuracy_from_all_attempts():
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
    assert summary["field_completion_rate"] == 0.25
    assert summary["average_processing_seconds"] == 501
    assert summary["conditional_average_processing_seconds"] == 3
    assert summary["company_overall_exact_match_rate"] == 0.5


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


@pytest.mark.parametrize("truth", [None, "", "   "])
def test_missing_ground_truth_is_unscorable_never_a_perfect_match(truth):
    metrics = evaluate.field_metrics("", truth)
    assert metrics["score_status"] == "UNSCORABLE"
    assert metrics["scored"] is False
    for key in (
        "exact_match",
        "normalized_match",
        "text_similarity",
        "character_error_rate",
        "word_error_rate",
    ):
        assert metrics[key] is None


def test_summary_keeps_failed_jobs_in_overall_denominators():
    perfect = evaluate.field_metrics("PT TEST", "PT TEST")
    absent = evaluate.field_metrics("", "PT TEST")
    rows = [
        {
            "requested_mode": "ocr",
            "approach_available": available,
            "company": perfect if available else absent,
            "address": perfect if available else absent,
            "document_processing_seconds": 2 if available else 4,
        }
        for available in (True, False)
    ]
    summary = evaluate.summarize(rows)["ocr"]
    assert summary["processing_availability_rate"] == 0.5
    assert summary["conditional_extraction_accuracy"] == 1
    assert summary["overall_extraction_success_rate"] == 0.5
    assert summary["denominators"]["overall_extraction_success_rate"] == 2
    assert summary["denominators"]["conditional_extraction_accuracy"] == 1
    assert summary["field_completion_rate"] == 0.5
    assert summary["extraction_failure_rate"] == 0.5
    assert summary["average_processing_seconds"] == 3


@pytest.mark.parametrize(
    "change",
    [
        {"documents": []},
        {"documents": "wrong"},
        {"documents": [None]},
        {"documents": [{"id": "x", "pages": "one.png", "ground_truth": {}}]},
    ],
)
def test_manifest_structure_rejected_before_model_access(tmp_path, local_boundaries, change):
    path, _ = manifest_file(tmp_path, **change)
    with pytest.raises(ValueError):
        evaluate.evaluate_manifest(path)
    local_boundaries[0].health_check.assert_not_called()


def test_extractor_exception_is_an_observed_failure_not_a_dropped_document(tmp_path, local_boundaries):
    path, _ = manifest_file(tmp_path)
    local_boundaries[3].side_effect = TimeoutError("PRIVATE DOCUMENT")
    result = evaluate.evaluate_manifest(path)
    assert result["measurements"][0]["processing_status"] == "FAILED"
    assert result["summary"]["ocr"]["requested_documents"] == 1
    assert result["summary"]["ocr"]["overall_extraction_success_rate"] == 0
    assert "PRIVATE DOCUMENT" not in json.dumps(result)


@pytest.mark.parametrize(
    "predicted,truth,kwargs",
    [
        (1, "real", {}),
        ("real", 1, {}),
        ("real", "real", {"scorable": "false"}),
        ("real", "real", {"hallucination": 1}),
        ("real", "real", {"human_corrected": "yes"}),
    ],
)
def test_metrics_reject_nontext_or_inferred_annotation_types(predicted, truth, kwargs):
    with pytest.raises(ValueError):
        evaluate.field_metrics(predicted, truth, **kwargs)


@pytest.mark.parametrize(
    "manual,assisted", [(True, 1), (1, False), (float("nan"), 1), (1, float("inf")), (1, -1), (None, 1)]
)
def test_efficiency_rejects_nonobserved_or_nonfinite_durations(manual, assisted):
    with pytest.raises(ValueError):
        evaluate.efficiency(manual, assisted)


def test_unknown_reference_denominator_and_human_review_are_explicit():
    unscorable = evaluate.field_metrics("extracted", None)
    known = evaluate.field_metrics("Jl. Test", "Jl. Test", hallucination=False, human_corrected=True)
    summary = evaluate.summarize(
        [
            {
                "requested_mode": "ocr",
                "approach_available": True,
                "company": unscorable,
                "address": known,
                "document_processing_seconds": 1,
            }
        ]
    )["ocr"]
    assert summary["overall_extraction_success_rate"] is None
    assert summary["denominators"]["overall_extraction_success_rate"] == 0
    assert summary["company_unscorable_documents"] == 1
    assert summary["company_exact_match_rate"] is None
    assert summary["address_exact_match_rate"] == 1
    assert summary["hallucination_rate"] == 0
    assert summary["human_correction_rate"] == 1
    assert summary["denominators"]["human_correction_rate"] == 1


def test_component_text_coverage_uses_only_explicit_annotations_and_token_boundaries():
    components = {"building_number": "25", "district": "Wonokromo", "province": None}
    metrics = evaluate.component_metrics("Jl. TEST 125 Kecamatan Wonokromo", components)
    assert metrics["building_number"]["text_present"] is False
    assert metrics["district"]["text_present"] is True
    assert metrics["province"]["text_present"] is None
    summary = evaluate.summarize(
        [
            {
                "requested_mode": "ocr",
                "approach_available": True,
                "company": evaluate.field_metrics("PT TEST", "PT TEST"),
                "address": evaluate.field_metrics("Jl TEST", "Jl TEST"),
                "address_components": metrics,
                "document_processing_seconds": 1,
            }
        ]
    )["ocr"]
    assert summary["address_component_metrics"]["district"] == {"surface_text_coverage": 1, "denominator": 1}
    assert summary["address_component_metrics"]["province"]["denominator"] == 0


@pytest.mark.parametrize(
    "mutation",
    [
        lambda sample: sample.update(id=12),
        lambda sample: sample.update(ground_truth=[]),
        lambda sample: sample.update(ground_truth={"nama_perusahaan": 15, "alamat": None}),
        lambda sample: sample.update(
            ground_truth={"nama_perusahaan": {"value": "", "scorable": True}, "alamat": None}
        ),
        lambda sample: sample.update(pages=[42]),
        lambda sample: sample.update(pages=["one.png", "one.png"]),
        lambda sample: sample.update(pages=["../one.png"]),
        lambda sample: sample.update(pages=["one.txt"]),
        lambda sample: sample.update(pages=["/tmp/outside.png"]),
        lambda sample: sample.update(address_components={"made_up_region": "x"}),
        lambda sample: sample.update(address_components=[]),
        lambda sample: sample.update(human_review=[]),
        lambda sample: sample.update(human_review={"nama_perusahaan": {"hallucination": "yes"}}),
        lambda sample: sample.update(human_review={"unknown": {}}),
        lambda sample: sample.update(manual_workflow_seconds=0),
    ],
)
def test_invalid_annotation_or_path_rejected_in_preflight(tmp_path, local_boundaries, mutation):
    path, data = manifest_file(tmp_path)
    mutation(data["documents"][0])
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        evaluate.evaluate_manifest(path)
    local_boundaries[0].health_check.assert_not_called()


def test_duplicate_document_ids_and_unknown_preprocessing_rejected(tmp_path, local_boundaries):
    path, data = manifest_file(tmp_path)
    data["documents"].append(dict(data["documents"][0]))
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="unik"):
        evaluate.evaluate_manifest(path)
    data["documents"] = data["documents"][:1]
    data["preprocessing"] = "unmeasured-magic"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="preprocessing"):
        evaluate.evaluate_manifest(path)
    local_boundaries[0].health_check.assert_not_called()


def test_unreadable_page_is_counted_as_failure_without_sensitive_exception_text(tmp_path, local_boundaries):
    path, _ = manifest_file(tmp_path)
    (tmp_path / "one.png").write_bytes(b"corrupt private archive")
    result = evaluate.evaluate_manifest(path)
    assert result["measurements"][0]["processing_status"] == "FAILED"
    assert result["summary"]["ocr"]["extraction_failure_rate"] == 1
    local_boundaries[3].assert_not_called()
    assert "corrupt private archive" not in json.dumps(result)


@pytest.mark.parametrize(
    "budget", ["MAX_PAGE_BYTES", "MAX_DOCUMENT_BYTES", "MAX_PAGE_PIXELS", "MAX_OCR_CHARACTERS"]
)
def test_ocr_resource_limit_is_an_observed_failed_job(tmp_path, local_boundaries, monkeypatch, budget):
    path, _ = manifest_file(tmp_path)
    monkeypatch.setattr(evaluate, budget, 1)
    result = evaluate.evaluate_manifest(path)
    assert result["measurements"][0]["processing_status"] == "FAILED"
    local_boundaries[3].assert_not_called()


def test_actual_format_must_match_extension(tmp_path, local_boundaries):
    path, _ = manifest_file(tmp_path)
    Image.new("RGB", (64, 80), "white").save(tmp_path / "one.png", format="JPEG")
    result = evaluate.evaluate_manifest(path)
    assert result["measurements"][0]["processing_status"] == "FAILED"
    local_boundaries[3].assert_not_called()


def test_health_exception_is_unavailable_not_a_lost_measurement(tmp_path, local_boundaries):
    path, _ = manifest_file(tmp_path)
    local_boundaries[0].health_check.side_effect = ConnectionError("secret endpoint token")
    result = evaluate.evaluate_manifest(path)
    assert result["model_info"] == {"available": False, "error_type": "ConnectionError"}
    assert result["summary"]["ocr"]["processing_availability_rate"] == 0
    assert "secret endpoint" not in json.dumps(result)


def test_annotations_and_ambiguous_reference_are_applied_to_manifest_result(tmp_path, local_boundaries):
    path, data = manifest_file(tmp_path)
    data["documents"][0].update(
        ground_truth={"nama_perusahaan": {"value": None, "scorable": False}, "alamat": "Jl. Test No. 1"},
        address_components={"street": "Jl. Test", "district": None},
        human_review={"alamat": {"hallucination": False, "human_corrected": True}},
    )
    path.write_text(json.dumps(data))
    result = evaluate.evaluate_manifest(path)
    assert result["metrics_version"] == evaluate.METRICS_VERSION
    assert result["measurements"][0]["company"]["score_status"] == "UNSCORABLE"
    assert result["measurements"][0]["address_components"]["street"]["text_present"]
    assert result["summary"]["ocr"]["denominators"]["human_correction_rate"] == 1


def test_images_are_closed_before_next_page_opens(tmp_path, local_boundaries, monkeypatch):
    path, _ = manifest_file(tmp_path)
    _, reader, _, _ = local_boundaries
    seen = []

    def read(image):
        if seen:
            with pytest.raises(ValueError, match="closed"):
                seen[-1].getpixel((0, 0))
        seen.append(image)
        return "readable OCR", "RapidOCR"

    reader.side_effect = read
    result = evaluate.evaluate_manifest(path)
    assert result["measurements"][0]["approach_available"]
    assert len(seen) == 2
    with pytest.raises(ValueError, match="closed"):
        seen[-1].getpixel((0, 0))
