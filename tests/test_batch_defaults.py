from unittest.mock import patch
import pytest
from PIL import Image
from config.settings import AISettings, get_settings
from modules.archive_session_manager import ArchiveService
from modules.archive_numbering import WorkflowError


@pytest.mark.parametrize('old_mode', ['vision', 'hybrid', 'regex', 'ocr'])
def test_ocr_is_fixed_even_with_legacy_environment(monkeypatch, old_mode):
    monkeypatch.setenv("DEFAULT_EXTRACTION_MODE", old_mode)
    get_settings.cache_clear()
    assert get_settings().default_extraction_mode == "ocr"
    with pytest.raises(ValueError):
        AISettings(default_extraction_mode="external")
    get_settings.cache_clear()


def test_frozen_batch_rejects_collection_mutations():
    for stage in ("FINALIZED", "SUBMITTING", "RECONCILIATION", "FINALIZING", "READY_TO_CLOSE"):
        with pytest.raises(WorkflowError):
            ArchiveService._active(
                {"status": "ACTIVE", "submission_mode": "BOX_BATCH", "workflow_stage": stage}
            )


@pytest.mark.parametrize('old_mode', ['vision', 'hybrid', 'regex', 'ocr'])
def test_every_job_uses_ocr_text_without_sending_images_and_preserves_original(old_mode):
    from modules.processing_worker import process_document

    original = Image.new("RGB", (80, 120), "white")
    processed = Image.new("RGB", (80, 120), "gray")
    job = {"id": 1, "mode": old_mode, "options_json": "{}", "preprocessing": "normal"}
    with (
        patch("modules.processing_worker.read_original_pages", return_value=[original]),
        patch("modules.preprocessor.preprocess_image", return_value=processed) as enhance,
        patch("modules.ocr_engine.run_ocr_with_metadata", return_value=('Nama Perusahaan: PT UJI', 'RapidOCR')) as ocr,
        patch("modules.extractor.extract_document", return_value=({}, {})) as extract,
    ):
        _, metadata, text = process_document({}, job)
    enhance.assert_called_once()
    ocr.assert_called_once_with(processed)
    assert extract.call_args.kwargs == {'mode': 'ocr'}
    assert 'Nama Perusahaan: PT UJI' in text
    assert original.getpixel((0, 0)) == (255, 255, 255)
    assert metadata["ocr_engines"] == ['RapidOCR']
