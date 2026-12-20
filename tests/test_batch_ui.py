"""Collection UI cannot dispatch individual forms or repeat validated hardfiles."""

from unittest.mock import Mock, patch


def test_batch_progress_separates_validation_and_form_receipts():
    from views.common import session_progress

    rows = [
        {"id": 1, "verification_status": "TERVERIFIKASI", "google_form_status": "VERIFIED"},
        {"id": 2, "verification_status": "TERVERIFIKASI", "google_form_status": "SUBMISSION_CONFIRMED"},
        {"id": 3, "verification_status": "PERLU_DIPERIKSA", "google_form_status": "EXTRACTED"},
        {"id": 4, "google_form_status": "DISCARDED"},
    ]
    progress = session_progress({"estimated_document_count": 2}, rows)
    assert progress["validated"] == 2 and progress["confirmed"] == 1
    assert progress["needs_validation"] == 1 and progress["total"] == 3
    assert progress["validation_progress"] == 1.0 and progress["submission_progress"] == 1 / 3


def test_next_collection_record_skips_verified_without_losing_session_metadata():
    from views.common import advance_document

    state = {
        "selected_record": 1,
        "record:1:company": "Old company",
        "record:1:preview": object(),
        "active_session_id": 7,
        "officer_name": "Petugas Uji",
        "upload_generation": 1,
    }
    rows = [
        {"id": 1, "google_form_status": "VERIFIED", "verification_status": "TERVERIFIKASI"},
        {"id": 2, "google_form_status": "DRAFT", "verification_status": "PERLU_INPUT_MANUAL"},
    ]
    advance_document(state, rows, skip_verified=True)
    assert state["selected_record"] == 2 and state["active_session_id"] == 7
    assert state["officer_name"] == "Petugas Uji" and state["upload_generation"] == 2
    assert "record:1:company" not in state and "record:1:preview" not in state


def test_validate_hardfile_saves_and_advances_without_form_dispatch():
    from views.scanner import _verify_batch_record

    service = Mock()
    service.records.return_value = [
        {"id": 1, "google_form_status": "VERIFIED", "verification_status": "TERVERIFIKASI"}
    ]
    state = {
        "selected_record": 1,
        "record:1:company": "PT UJI",
        "record:1:address": "Jl. Uji",
        "record:1:year": "2016",
        "record:1:condition": "BAIK",
    }
    with patch("modules.form_dispatch.FormDispatch") as dispatch:
        _verify_batch_record(service, {"id": 8}, {"id": 7}, {"id": 1}, state)
    service.verify_record.assert_called_once_with(1, 8, "PT UJI", "Jl. Uji", "2016", "BAIK", expected_version=0)
    dispatch.assert_not_called()
    assert state["selected_record"] is None
    assert "record:1:company" not in state
    assert state["return_to_validation:7"] is True
