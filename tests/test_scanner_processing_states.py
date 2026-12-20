"""Scanner acquisition, asynchronous reading and manual correction recovery states."""

from __future__ import annotations

import io
from unittest.mock import Mock, patch
from PIL import Image
import pytest

from views import scanner
from scanner_ui_helpers import USER, button, check_ok, component, make_record


@pytest.mark.parametrize("status", ["QUEUED", "RUNNING"])
def test_pending_reader_can_be_cancelled_without_touching_verified_data(status):
    job = {"id": 5, "status": status, "worker_online": False, "waiting_seconds": 3, "global_pending": 2}
    with (
        component("_poll_processing") as (app, service),
        patch("modules.processing_queue.ProcessingQueue") as factory,
    ):
        queue = factory.return_value
        queue.latest.return_value = job
        queue.cancel.side_effect = lambda *args: job.update(status="CANCELLED")
        app.session_state["record:11:company"] = "PT HUMAN"
        app.run()
        check_ok(app)
        assert any("Worker pembacaan belum terdeteksi" in item.value for item in app.warning)
        button(app, "Batalkan Pembacaan").click().run()
        check_ok(app)
        queue.cancel.assert_called_once_with(5, 9)
        service.save_extraction.assert_not_called()
        assert app.session_state["record:11:company"] == "PT HUMAN"


@pytest.mark.parametrize("status", ["SUCCEEDED", "STALE", "FAILED"])
def test_reader_terminal_state_preserves_manual_corrections_or_clears_stale_widgets(status):
    with (
        component("_poll_processing") as (app, _),
        patch("modules.processing_queue.ProcessingQueue") as factory,
    ):
        factory.return_value.latest.return_value = {
            "id": 5,
            "status": status,
            "failure_reason": "Proses ulang atau isi manual",
        }
        app.session_state["record:11:company"] = "PT HUMAN"
        app.session_state["processing_watch:11"] = 5
        app.run()
        check_ok(app)
        assert app.session_state["processing_seen:11"] == 5
        assert "processing_watch:11" not in app.session_state
        if status == "SUCCEEDED":
            assert "record:11:company" not in app.session_state
        else:
            assert app.session_state["record:11:company"] == "PT HUMAN"
        if status == "FAILED":
            assert any("isi manual" in item.value for item in app.warning)


def test_reader_revocation_removes_session_before_queue_access():
    with (
        component("_poll_processing", fresh=None) as (app, _),
        patch("modules.processing_queue.ProcessingQueue") as queue,
    ):
        app.run()
        check_ok(app)
        assert "session_token" not in app.session_state
        queue.assert_not_called()


def test_reader_database_failure_and_absent_job_are_safe():
    with (
        component("_poll_processing") as (app, _),
        patch("modules.processing_queue.ProcessingQueue") as factory,
    ):
        factory.return_value.latest.side_effect = RuntimeError("PRIVATE")
        app.run()
        check_ok(app)
        assert app.error and not any("PRIVATE" in item.value for item in app.error)
        factory.return_value.latest.side_effect = None
        factory.return_value.latest.return_value = None
        app.run()
        check_ok(app)
        assert not app.warning


@pytest.mark.parametrize("error", [None, ValueError("Tahun tidak valid"), OSError("PRIVATE")])
def test_autosave_records_errors_without_changing_session_defaults(error):
    service = Mock()
    state = {
        "session_token": "token",
        "record:11:company": "PT TEST",
        "record:11:address": "Jl. Test",
        "record:11:year": "2016",
        "record:11:condition": "RUSAK",
        "record:11:verified": True,
    }
    service.save_corrections.side_effect = error
    with (
        patch("views.scanner.st.session_state", state),
        patch("modules.auth_manager.validate_session_token", return_value=USER),
    ):
        scanner._autosave(service, USER, 11)
    service.save_corrections.assert_called_once_with(11, 9, "PT TEST", "Jl. Test", "2016", "RUSAK", expected_version=0)
    service.update_defaults.assert_not_called()
    if error is None:
        assert state["record:11:save_error"] == "" and state["record:11:verified"] is False
    elif isinstance(error, ValueError):
        assert state["record:11:save_error"] == "Tahun tidak valid"
    else:
        assert "PRIVATE" not in state["record:11:save_error"]


def test_autosave_ignores_revoked_or_other_officer_sessions():
    for fresh in (None, {"id": 8}):
        service = Mock()
        with (
            patch("views.scanner.st.session_state", {"session_token": "token"}),
            patch("modules.auth_manager.validate_session_token", return_value=fresh),
        ):
            scanner._autosave(service, USER, 11)
        service.save_corrections.assert_not_called()


@pytest.mark.parametrize("error", [ValueError("Dokumen asli tidak tersedia"), OSError("PRIVATE DISK")])
def test_document_storage_error_cannot_enqueue_reading(error):
    with (
        component("render_document") as (app, _),
        patch("views.scanner.stored_page_references", side_effect=error),
        patch("modules.processing_queue.ProcessingQueue") as factory,
    ):
        app.run()
        check_ok(app)
        assert app.error
        assert not any("PRIVATE DISK" in item.value for item in app.error)
        factory.assert_not_called()


def test_document_page_selection_and_adjustment_enqueue_only_selected_pages():
    image = Image.new("RGB", (240, 240), "white")
    refs = [{"path": "synthetic-a", "page": 0}, {"path": "synthetic-a", "page": 1}]
    with (
        component("render_document", records=[make_record(google_form_status="EXTRACTED")]) as (app, service),
        patch("views.scanner.stored_page_references", return_value=refs),
        patch("views.scanner.load_page_preview", return_value=image) as preview,
        patch("modules.preprocessor.image_quality_warnings", return_value=["Gambar perlu diperjelas"]),
        patch("modules.processing_queue.ProcessingQueue") as factory,
    ):
        queue = factory.return_value
        queue.latest.return_value = None
        queue.enqueue.return_value = {"id": 33}
        app.session_state["record:11:mode"] = "vision"
        app.run()
        check_ok(app)
        assert not any(widget.label == "Metode Pembacaan" for widget in app.selectbox)
        assert "record:11:mode" not in app.session_state
        assert any(expander.label == "Penyesuaian Gambar (Opsional)" for expander in app.expander)
        app.multiselect(key="record:11:selected_pages").set_value([1]).run()
        app.select_slider(key="record:11:rotation").set_value(90).run()
        app.checkbox(key="record:11:deskew").check().run()
        app.slider(key="record:11:crop").set_value(5).run()
        app.selectbox(key="record:11:page").set_value(1).run()
        app.select_slider(key="record:11:preview_angle").set_value(90).run()
        assert preview.call_count == 2
        button(app, "Proses Ulang").click().run()
        check_ok(app)
        queue.enqueue.assert_called_once_with(
            11,
            9,
            mode="ocr",
            preprocess_mode="normal",
            options={"pages": [1], "rotation": 90, "deskew": True, "crop": 5},
        )
        service.verify_record.assert_not_called()
        assert app.session_state["processing_watch:11"] == 33


def test_document_failed_retry_shows_error_without_losing_corrections():
    image = Image.new("RGB", (240, 240), "white")
    with (
        component(
            "render_document",
            records=[make_record(google_form_status="EXTRACTED", extraction_method="vision")],
        ) as (app, _),
        patch("views.scanner.stored_page_references", return_value=[{"path": "synthetic", "page": 0}]),
        patch("views.scanner.load_page_preview", return_value=image),
        patch("modules.preprocessor.image_quality_warnings", return_value=[]),
        patch("modules.processing_queue.ProcessingQueue") as factory,
    ):
        queue = factory.return_value
        queue.latest.return_value = {
            "id": 33,
            "status": "FAILED",
            "failure_reason": "Isi manual atau proses ulang",
        }
        queue.enqueue.side_effect = ValueError("Antrean pembacaan penuh")
        app.session_state["processing_seen:11"] = 33
        app.session_state["record:11:company"] = "PT HUMAN"
        app.run()
        check_ok(app)
        assert any("Isi manual" in item.value for item in app.warning)
        app.multiselect(key="record:11:selected_pages").set_value([]).run()
        assert button(app, "Proses Ulang").disabled
        app.multiselect(key="record:11:selected_pages").set_value([0]).run()
        button(app, "Proses Ulang").click().run()
        check_ok(app)
        assert any("Antrean pembacaan penuh" in item.value for item in app.error)
        assert app.session_state["record:11:company"] == "PT HUMAN"
        assert queue.enqueue.call_args.kwargs["mode"] == "ocr"


@pytest.mark.parametrize("failure", [False, True])
def test_queue_reordering_uses_existing_hardfile_ids_and_reports_conflicts(failure):
    rows = [
        make_record(google_form_status="EXTRACTED", verification_status="DATA_TERBACA"),
        make_record(id=12, queue_order=2, google_form_status="EXTRACTED", verification_status="DATA_TERBACA"),
    ]
    with component("render_queue", records=rows) as (app, service):
        if failure:
            service.reorder_queue.side_effect = ValueError("Urutan dibekukan oleh pengiriman")
        app.session_state["record:12:preview"] = "other page cache"
        app.session_state["queue_selection:7"] = 987
        app.run()
        check_ok(app)
        assert "record:12:preview" not in app.session_state
        app.number_input(key="order:11").set_value(2).run()
        button(app, "Simpan Urutan Antrean").click().run()
        check_ok(app)
        service.reorder_queue.assert_called_once_with(7, 9, [12, 11])
        service.verify_record.assert_not_called()
        if failure:
            assert any("Urutan dibekukan" in item.value for item in app.error)
        else:
            assert any("Urutan antrean diperbarui" in item.value for item in app.success)


def synthetic_upload(name="synthetic.png", image_format="PNG"):
    raw = io.BytesIO()
    Image.new("RGB", (160, 160), "white").save(raw, format=image_format)
    raw.name = name
    return raw


@pytest.mark.parametrize("camera", [False, True])
def test_upload_grouping_creates_hardfiles_without_treating_pages_as_archive_quantity(camera):
    uploads = [
        synthetic_upload("a.jpg", "JPEG") if camera else synthetic_upload("a.png"),
        synthetic_upload("b.png"),
        synthetic_upload("c.png"),
    ]
    with (
        component("render_upload") as (app, service),
        patch("views.scanner.st.file_uploader", return_value=[] if camera else uploads),
        patch("views.scanner.st.camera_input", return_value=uploads[0] if camera else None),
        patch("modules.storage_manager.save_draft_documents") as save,
        patch("modules.form_dispatch.FormDispatch") as dispatch,
    ):
        save.return_value = {"folder": "synthetic-folder", "document_hash": "hash"}
        service.create_draft.side_effect = [{"id": 11}, {"id": 12}]
        if not camera:
            app.session_state['batch_grouping:7:0'] = True
        app.run()
        check_ok(app)
        if not camera:
            app.radio(key="group_mode:0").set_value("Beberapa hardfile").run()
            app.number_input(key="group:0:1").set_value(1).run()
            app.number_input(key="group:0:2").set_value(2).run()
            button(app, "Simpan Pengelompokan dan Baca Otomatis").click().run()
        check_ok(app)
        assert service.create_draft.call_count == (1 if camera else 2)
        assert save.call_count == (1 if camera else 2)
        assert all(call.kwargs['auto_process'] for call in service.create_draft.call_args_list)
        assert len(save.call_args_list[0].args[2]) == (1 if camera else 2)
        assert app.session_state["selected_record"] == 11
        assert app.session_state["upload_generation"] == 1
        dispatch.assert_not_called()
        service.verify_record.assert_not_called()


@pytest.mark.parametrize("camera", [False, True])
def test_corrupt_upload_never_creates_partial_database_record(camera):
    raw = io.BytesIO(b"not an image")
    raw.name = "broken.png"
    with (
        component("render_upload") as (app, service),
        patch("views.scanner.st.file_uploader", return_value=[] if camera else [synthetic_upload(), raw]),
        patch("views.scanner.st.camera_input", return_value=raw if camera else None),
        patch("modules.storage_manager.save_draft_documents") as storage,
    ):
        app.run()
        check_ok(app)
        assert app.error
        service.create_draft.assert_not_called()
        storage.assert_not_called()
