"""Scanner review and batch/legacy submission recovery through real Streamlit widgets.

Service and transport boundaries use synthetic fixtures; no Google requests or SQL.
"""

from __future__ import annotations

import json
from unittest.mock import patch
import pytest

from scanner_ui_helpers import button, check_ok, component, make_record, make_session


@pytest.mark.parametrize("fresh", [None, {"id": 10}, {"id": 9, "must_change_password": True}])
def test_batch_readiness_checks_auth_before_reading_archive_data(fresh):
    with component("render_box_batch", fresh=fresh) as (app, service):
        app.run()
        check_ok(app)
        assert any("Sesi login berakhir" in item.value for item in app.warning)
        service.box_batch_status.assert_not_called()


@pytest.mark.parametrize("transport", [None, "browser"])
def test_frozen_batch_requires_transport_and_explicit_start(transport):
    with (
        component("render_box_batch") as (app, service),
        patch("modules.form_dispatch.configured_transport", return_value=transport),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        app.run()
        check_ok(app)
        assert button(app, "Kirim Boks ke Google Form").disabled is (transport is None)
        factory.return_value.enqueue_box.assert_not_called()
        assert all(w.label != "Simpan Validasi dan Lanjut Hardfile" for w in app.button)
        if transport:
            button(app, "Kirim Boks ke Google Form").click().run()
            check_ok(app)
            factory.return_value.enqueue_box.assert_called_once_with(7, 9)
            service.verify_record.assert_not_called()
        else:
            assert any("belum tersedia" in item.value for item in app.warning)


def test_batch_status_failure_is_redacted_and_never_attempts_network():
    with (
        component("render_box_batch") as (app, service),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        service.box_batch_status.side_effect = RuntimeError("PRIVATE DATABASE DETAIL")
        app.run()
        check_ok(app)
        assert any("Operasi belum berhasil" in item.value for item in app.error)
        assert not any("PRIVATE" in item.value for item in app.error)
        factory.assert_not_called()


def test_restore_review_blocks_submission_until_acknowledged():
    session = make_session(restore_review_required=1)
    with (
        component("render_box_batch", session=session) as (app, service),
        patch("modules.form_dispatch.configured_transport", return_value="browser"),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        app.run()
        check_ok(app)
        assert not any(w.label == "Kirim Boks ke Google Form" for w in app.button)
        assert button(app, "Konfirmasi Pemeriksaan Pemulihan").disabled
        next(w for w in app.checkbox if w.key == "restore_checked:7").check().run()
        next(w for w in app.text_input if w.key == "restore_reason:7").set_value(
            "Bukti pemulihan sudah diperiksa"
        ).run()
        button(app, "Konfirmasi Pemeriksaan Pemulihan").click().run()
        check_ok(app)
        service.acknowledge_restored_box.assert_called_once_with(7, 9, "Bukti pemulihan sudah diperiksa")
        factory.return_value.enqueue_box.assert_not_called()


@pytest.mark.parametrize(
    "outcome,expected", [("Dipastikan belum terkirim", "NOT_SENT"), ("Sudah berhasil terkirim", "CONFIRMED")]
)
def test_uncertain_record_requires_evidence_before_reconciliation(outcome, expected):
    session = make_session(workflow_stage="RECONCILIATION")
    rows = [make_record(google_form_status="AUTO_UNCERTAIN")]
    with (
        component("render_box_batch", session=session, records=rows) as (app, _),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        dispatcher = factory.return_value
        dispatcher.latest.return_value = {"id": "attempt", "status": "UNCERTAIN"}
        app.run()
        check_ok(app)
        assert button(app, "Proses Record yang Dipastikan Belum Terkirim").disabled
        assert button(app, "Simpan Hasil Rekonsiliasi").disabled
        app.selectbox(key="batch_outcome:7:11").set_value(outcome).run()
        app.text_input(key="batch_reason:7:11").set_value("Dokumen dan bukti pengiriman diperiksa").run()
        app.checkbox(key="batch_ack:7:11").check().run()
        button(app, "Simpan Hasil Rekonsiliasi").click().run()
        check_ok(app)
        dispatcher.reconcile.assert_called_once_with(
            11, 9, expected, "Dokumen dan bukti pengiriman diperiksa"
        )
        dispatcher.retry_box.assert_not_called()
        assert rows[0]["nomor_berkas"] is None


def test_known_not_sent_batch_can_be_retried_without_changing_reserved_number():
    rows = [make_record(google_form_status="SUBMISSION_FAILED", failure_reason="Belum dikirim")]
    with (
        component(
            "render_box_batch", session=make_session(workflow_stage="RECONCILIATION"), records=rows
        ) as (app, _),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        factory.return_value.latest.return_value = {"id": "attempt", "status": "NOT_SENT"}
        app.run()
        check_ok(app)
        assert not button(app, "Proses Record yang Dipastikan Belum Terkirim").disabled
        button(app, "Proses Record yang Dipastikan Belum Terkirim").click().run()
        check_ok(app)
        factory.return_value.retry_box.assert_called_once_with(7, 9)
        assert rows[0]["provisional_file_number"] == 1 and rows[0]["nomor_berkas"] is None


@pytest.mark.parametrize("stage", ["SUBMITTING", "RECONCILIATION"])
def test_running_attempt_cannot_be_manually_reconciled(stage):
    with (
        component(
            "render_box_batch",
            session=make_session(workflow_stage=stage),
            records=[make_record(google_form_status="AUTO_SUBMITTING")],
        ) as (app, _),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        factory.return_value.latest.return_value = {"status": "RUNNING"}
        app.run()
        check_ok(app)
        assert any("Tunggu statusnya" in item.value for item in app.info)
        assert not any(w.label == "Simpan Hasil Rekonsiliasi" for w in app.button)
        factory.return_value.reconcile.assert_not_called()


def test_reconciliation_rejection_keeps_record_uncertain():
    with (
        component(
            "render_box_batch",
            session=make_session(workflow_stage="RECONCILIATION"),
            records=[make_record(google_form_status="AUTO_UNCERTAIN")],
        ) as (app, _),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        factory.return_value.latest.return_value = {"status": "UNCERTAIN"}
        factory.return_value.reconcile.side_effect = ValueError("Bukti belum cukup")
        app.run()
        app.selectbox(key="batch_outcome:7:11").set_value("Dipastikan belum terkirim").run()
        app.text_input(key="batch_reason:7:11").set_value("Sudah dilakukan pemeriksaan").run()
        app.checkbox(key="batch_ack:7:11").check().run()
        button(app, "Simpan Hasil Rekonsiliasi").click().run()
        check_ok(app)
        assert any("Bukti belum cukup" in item.value for item in app.error)
        assert button(app, "Proses Record yang Dipastikan Belum Terkirim").disabled


@pytest.mark.parametrize("failed", [False, True])
def test_recap_retry_is_local_and_does_not_create_new_form_attempts(failed):
    with (
        component(
            "render_box_batch",
            session=make_session(workflow_stage="FINALIZING", recap_status="FAILED" if failed else "PENDING"),
        ) as (app, service),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        app.run()
        check_ok(app)
        factory.return_value.enqueue_box.assert_not_called()
        if failed:
            button(app, "Coba Lagi Rekap Boks").click().run()
            check_ok(app)
            service.retry_box_outputs.assert_called_once_with(7, 9)
        else:
            assert not any(w.label == "Coba Lagi Rekap Boks" for w in app.button)


@pytest.mark.parametrize("invalid", ["missing", "outside", "corrupt"])
def test_invalid_recap_cannot_close_a_box_but_can_request_local_rebuild(tmp_path, invalid):
    root = tmp_path / "storage"
    root.mkdir()
    path = (tmp_path if invalid == "outside" else root) / "recap.xlsx"
    if invalid != "missing":
        path.write_bytes(b"synthetic workbook boundary")
    with (
        component(
            "render_box_batch", session=make_session(workflow_stage="READY_TO_CLOSE", recap_path=str(path))
        ) as (app, service),
        patch("modules.storage_manager.STORAGE_ROOT", root),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        service._good_recap.return_value = invalid != "corrupt"
        app.run()
        check_ok(app)
        assert button(app, "Tutup Sesi Boks").disabled
        button(app, "Coba Lagi Rekap Boks").click().run()
        check_ok(app)
        service.retry_box_outputs.assert_called_once_with(7, 9)
        service.close_box_batch.assert_not_called()
        factory.return_value.enqueue_box.assert_not_called()


def test_good_recap_allows_explicit_close_and_clears_current_selection(tmp_path):
    path = tmp_path / "box" / "recap.xlsx"
    path.parent.mkdir()
    path.write_bytes(b"workbook boundary")
    with (
        component(
            "render_box_batch", session=make_session(workflow_stage="READY_TO_CLOSE", recap_path=str(path))
        ) as (app, service),
        patch("modules.storage_manager.STORAGE_ROOT", tmp_path),
    ):
        service._good_recap.return_value = True
        app.session_state["selected_record"] = 11
        app.run()
        check_ok(app)
        assert not button(app, "Tutup Sesi Boks").disabled
        button(app, "Tutup Sesi Boks").click().run()
        check_ok(app)
        service.close_box_batch.assert_called_once_with(7, 9)
        assert "selected_record" not in app.session_state


@pytest.mark.parametrize("fresh", [None, {"id": 2}])
def test_legacy_submission_revocation_cannot_poll_dispatcher(fresh):
    with (
        component("_poll_submission", fresh=fresh) as (app, _),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        app.run()
        check_ok(app)
        assert any("Sesi login berakhir" in item.value for item in app.warning)
        factory.assert_not_called()


def test_legacy_missing_submission_attempt_requires_administrator():
    with component("_poll_submission") as (app, _), patch("modules.form_dispatch.FormDispatch") as factory:
        factory.return_value.latest.return_value = None
        app.run()
        check_ok(app)
        assert any("Antrean pengiriman belum tersedia" in item.value for item in app.warning)
        factory.return_value.enqueue.assert_not_called()


@pytest.mark.parametrize("failure", [False, True])
def test_legacy_receipt_finalization_does_not_resubmit_and_preserves_unresolved_failure(failure):
    with (
        component("_poll_submission") as (app, service),
        patch("modules.form_dispatch.FormDispatch") as factory,
    ):
        dispatcher = factory.return_value
        dispatcher.latest.return_value = {"id": 55, "status": "SUBMITTED"}
        app.session_state["selected_record"] = 11
        service.records.return_value = [make_record(google_form_status="SUBMISSION_CONFIRMED")]
        if failure:
            dispatcher.finalize.side_effect = ValueError("Nomor perlu direkonsiliasi")
        app.session_state["record:11:company"] = "PT HUMAN"
        app.run()
        check_ok(app)
        dispatcher.finalize.assert_called_once_with(55)
        dispatcher.enqueue.assert_not_called()
        if failure:
            assert any("Nomor perlu direkonsiliasi" in item.value for item in app.warning)
            service.records.assert_not_called()
            assert app.session_state["record:11:company"] == "PT HUMAN"
        else:
            assert any("berhasil dikonfirmasi" in item.value for item in app.success)
            assert "record:11:company" not in app.session_state


@pytest.mark.parametrize(
    "status,outcome,expected",
    [
        ("UNCERTAIN", "Sudah berhasil terkirim", "CONFIRMED"),
        ("NOT_SENT", "Dipastikan belum terkirim", "NOT_SENT"),
    ],
)
def test_legacy_uncertain_receipt_requires_explicit_evidence_before_reconcile(status, outcome, expected):
    with component("_poll_submission") as (app, _), patch("modules.form_dispatch.FormDispatch") as factory:
        dispatcher = factory.return_value
        job = {"status": status}
        dispatcher.latest.return_value = job
        app.run()
        check_ok(app)
        assert button(app, "Simpan Hasil Rekonsiliasi").disabled
        button(app, "Periksa Status Lagi").click().run()
        check_ok(app)
        dispatcher.reconcile.assert_not_called()
        app.selectbox(key="auto_outcome:11").set_value(outcome).run()
        app.text_input(key="auto_evidence:11").set_value("Bukti pengiriman telah diperiksa").run()
        app.checkbox(key="auto_ack:11").check().run()
        dispatcher.reconcile.side_effect = lambda *args: job.update(status="QUEUED")
        button(app, "Simpan Hasil Rekonsiliasi").click().run()
        check_ok(app)
        dispatcher.reconcile.assert_called_once_with(11, 9, expected, "Bukti pengiriman telah diperiksa")
        dispatcher.enqueue.assert_not_called()
        assert any("menunggu worker" in item.value for item in app.info)


def test_legacy_reconciliation_failure_is_visible_and_never_sends():
    with component("_poll_submission") as (app, _), patch("modules.form_dispatch.FormDispatch") as factory:
        dispatcher = factory.return_value
        dispatcher.latest.return_value = {"status": "UNCERTAIN"}
        dispatcher.reconcile.side_effect = ValueError("Bukti harus diperbaiki")
        app.run()
        app.selectbox(key="auto_outcome:11").set_value("Dipastikan belum terkirim").run()
        app.text_input(key="auto_evidence:11").set_value("Sudah memeriksa response").run()
        app.checkbox(key="auto_ack:11").check().run()
        button(app, "Simpan Hasil Rekonsiliasi").click().run()
        check_ok(app)
        assert any("Bukti harus diperbaiki" in item.value for item in app.error)
        dispatcher.enqueue.assert_not_called()


@pytest.mark.parametrize(
    "method,message",
    [
        ("BROWSER_CONFIRMED", "Browser melihat halaman"),
        ("APPS_SCRIPT_CONFIRMED", "mengembalikan ID respons"),
        ("OFFICER_CONFIRMED", "dikonfirmasi oleh petugas"),
    ],
)
def test_legacy_confirmation_displays_actual_evidence_type(method, message):
    rows = [make_record(google_form_status="SUBMISSION_CONFIRMED", confirmation_method=method)]
    with component("render_submission", records=rows) as (app, service):
        app.run()
        check_ok(app)
        assert any(message in item.value for item in app.success)
        assert all(w.label != "Konfirmasi Berhasil Diinput" for w in app.button)
        service.confirm_submission.assert_not_called()


@pytest.mark.parametrize("failure", [False, True])
def test_batch_mapping_refresh_requires_reverification_and_reports_failure(failure):
    with component("_render_draft_controls") as (app, service):
        if failure:
            service.refresh_officer_mapping.side_effect = ValueError("Mapping petugas belum tersedia")
        app.session_state["record:11:verified"] = True
        app.run()
        button(app, "Perbarui Mapping dari Akun").click().run()
        check_ok(app)
        service.refresh_officer_mapping.assert_called_once_with(11, 9)
        service.verify_record.assert_not_called()
        if failure:
            assert any("Mapping petugas belum tersedia" in item.value for item in app.error)
        else:
            assert "record:11:verified" not in app.session_state


@pytest.mark.parametrize("failure", [False, True])
def test_batch_discard_requires_acknowledgement_and_reason(failure):
    with component("_render_draft_controls") as (app, service):
        if failure:
            service.discard_draft.side_effect = ValueError("Draft sudah dikirim")
        app.run()
        assert button(app, "Batalkan Draft").disabled
        app.checkbox(key="discard_ok:11").check().run()
        assert button(app, "Batalkan Draft").disabled
        app.text_input(key="discard_reason:11").set_value("Salah unggah hardfile").run()
        button(app, "Batalkan Draft").click().run()
        check_ok(app)
        service.discard_draft.assert_called_once_with(11, 9, "Salah unggah hardfile")
        if failure:
            assert any("Draft sudah dikirim" in item.value for item in app.error)
        else:
            assert any("dibatalkan secara tercatat" in item.value for item in app.success)


@pytest.mark.parametrize(
    "action,method",
    [
        ("Siapkan Google Form", "prepare_submission"),
        ("Perbarui Mapping dari Akun", "refresh_officer_mapping"),
    ],
)
def test_legacy_draft_actions_handle_rejected_changes(action, method):
    rows = [make_record(google_form_status="VERIFIED")]
    with component("render_submission", session=make_session(submission_mode="PER_RECORD"), records=rows) as (
        app,
        service,
    ):
        getattr(service, method).side_effect = ValueError("Operasi memerlukan pemeriksaan")
        app.run()
        button(app, action).click().run()
        check_ok(app)
        getattr(service, method).assert_called_once_with(11, 9)
        assert any("Operasi memerlukan pemeriksaan" in item.value for item in app.error)
        service.confirm_submission.assert_not_called()


@pytest.mark.parametrize("failure", [False, True])
def test_legacy_discard_retains_audit_instead_of_deleting_data(failure):
    with component(
        "render_submission",
        session=make_session(submission_mode="PER_RECORD"),
        records=[make_record(google_form_status="DRAFT")],
    ) as (app, service):
        if failure:
            service.discard_draft.side_effect = ValueError("Status sudah berubah")
        app.run()
        assert button(app, "Batalkan Draft").disabled
        app.text_input(key="discard_reason:11").set_value("Salah dokumen").run()
        app.checkbox(key="discard_ok:11").check().run()
        button(app, "Batalkan Draft").click().run()
        check_ok(app)
        service.discard_draft.assert_called_once_with(11, 9, "Salah dokumen")
        service.delete_record.assert_not_called()
        if failure:
            assert any("Status sudah berubah" in item.value for item in app.error)
        else:
            assert any("histori tetap tersimpan" in item.value for item in app.success)


@pytest.mark.parametrize("failure", [False, True])
def test_legacy_locked_recovery_requires_check_before_unlocking(failure):
    rows = [make_record(google_form_status="SUBMISSION_PENDING", failure_reason="Sambungan terputus")]
    with (
        component("render_submission", session=make_session(submission_mode="PER_RECORD"), records=rows) as (
            app,
            service,
        ),
        patch("modules.google_form_handler.build_prefilled_url", return_value="https://example.test/review"),
    ):
        if failure:
            service.reset_submission.side_effect = ValueError("Rekonsiliasi belum cukup")
        app.session_state["record:11:company"] = "PT HUMAN"
        app.run()
        assert button(app, "Buka Kembali Data untuk Koreksi").disabled
        app.checkbox(key="not_sent:11").check().run()
        app.text_input(key="reconcile_reason:11").set_value("Dipastikan belum dikirim").run()
        button(app, "Buka Kembali Data untuk Koreksi").click().run()
        check_ok(app)
        service.reset_submission.assert_called_once_with(11, 9, True, "Dipastikan belum dikirim")
        service.confirm_submission.assert_not_called()
        if failure:
            assert any("Rekonsiliasi belum cukup" in item.value for item in app.error)
        else:
            assert "record:11:company" not in app.session_state


def test_legacy_uncertain_delivery_can_record_failure_without_incrementing_sequence():
    rows = [make_record(google_form_status="FORM_OPENED")]
    with (
        component("render_submission", session=make_session(submission_mode="PER_RECORD"), records=rows) as (
            app,
            service,
        ),
        patch("modules.google_form_handler.build_prefilled_url", return_value="https://example.test/review"),
    ):
        app.run()
        assert button(app, "Konfirmasi Berhasil Diinput").disabled
        app.text_input(key="reason:11").set_value("Internet putus setelah form dibuka").run()
        button(app, "Catat Kendala Pengiriman").click().run()
        check_ok(app)
        service.fail_submission.assert_called_once_with(11, 9, "Internet putus setelah form dibuka")
        service.confirm_submission.assert_not_called()
        assert rows[0]["provisional_file_number"] == 1 and rows[0]["nomor_berkas"] is None


def test_legacy_prefill_failure_preserves_local_record_and_copy_payload():
    with (
        component("render_submission", records=[make_record(google_form_status="FORM_OPENED")]) as (
            app,
            service,
        ),
        patch(
            "modules.google_form_handler.build_prefilled_url",
            side_effect=ValueError("Mapping form belum lengkap"),
        ),
    ):
        app.run()
        check_ok(app)
        assert any("Mapping form belum lengkap" in item.value for item in app.error)
        assert any("PT TEST" in item.value for item in app.code)
        service.mark_form_opened.assert_not_called()


@pytest.mark.parametrize(
    "metadata,original,method",
    [
        ("broken-json", "broken-json", "regex"),
        ("broken-json", "broken-json", "manual"),
        (json.dumps({"conflicts": ["nama_perusahaan"], "warnings": ["Alamat tidak lengkap"]}), "[]", "regex"),
        (json.dumps({"conflicts": ["nama_perusahaan"], "warnings": ["Alamat tidak lengkap"]}), "[]", "manual"),
    ],
)
def test_verification_displays_fallback_and_missing_fields_without_hiding_year(metadata, original, method):
    row = make_record(
        google_form_status="EXTRACTED",
        verification_status="PERLU_INPUT_MANUAL",
        provisional_file_number=None,
        officer_form_mapping_snapshot=None,
        uraian_informasi="",
        alamat="",
        extraction_method=method,
        extraction_metadata=metadata,
        original_ai_output=original,
    )
    with (
        component("render_verification", records=[row]) as (app, service),
        patch("modules.form_dispatch.FormDispatch") as dispatch,
    ):
        app.session_state["record:11:save_error"] = "Perubahan belum tersimpan"
        app.session_state["ai_warnings:11"] = ["Hasil perlu diperiksa manual"]
        app.run()
        check_ok(app)
        assert app.text_input(key="record:11:year").value == "2015"
        assert any("Mapping Petugas" in item.value for item in app.warning)
        expected_warning = "Pembacaan cadangan" if method == "regex" else "belum berhasil"
        assert any(expected_warning in item.value for item in app.warning)
        assert any("wajib dilengkapi" in item.value for item in app.warning)
        assert any("Perubahan belum tersimpan" in item.value for item in app.error)
        assert button(app, "Simpan Validasi dan Lanjut Hardfile").disabled
        assert not any(
            w.label in {"Buka Google Form", "Verifikasi dan Kirim Google Form"} for w in app.button
        )
        dispatch.assert_not_called()
        service.verify_record.assert_not_called()
        if metadata.startswith("{"):
            assert any("data berbeda" in item.value for item in app.warning)
        else:
            assert any("Hasil perlu diperiksa" in item.value for item in app.warning)


def test_batch_validation_rejection_preserves_human_correction_and_never_submits():
    with (
        component(
            "render_verification",
            records=[
                make_record(
                    google_form_status="EXTRACTED",
                    verification_status="DATA_TERBACA",
                    provisional_file_number=None,
                )
            ],
        ) as (app, service),
        patch("modules.form_dispatch.FormDispatch") as dispatch,
    ):
        service.verify_record.side_effect = ValueError("Alamat harus dilengkapi")
        app.run()
        app.checkbox(key="record:11:verified").check().run()
        button(app, "Simpan Validasi dan Lanjut Hardfile").click().run()
        check_ok(app)
        assert any("Alamat harus dilengkapi" in item.value for item in app.error)
        assert app.text_input(key="record:11:company").value == "PT TEST"
        service.records.assert_not_called()
        dispatch.assert_not_called()


def test_legacy_verification_failure_stays_local_when_offline():
    row = make_record(
        google_form_status="EXTRACTED", verification_status="DATA_TERBACA", provisional_file_number=None
    )
    with (
        component(
            "render_verification", session=make_session(submission_mode="PER_RECORD"), records=[row]
        ) as (app, service),
        patch("modules.form_dispatch.configured_transport", return_value=None),
        patch("modules.form_dispatch.FormDispatch") as dispatch,
    ):
        service.verify_record.side_effect = ValueError("Tahun perlu diperiksa")
        app.run()
        app.checkbox(key="record:11:verified").check().run()
        button(app, "Verifikasi Data").click().run()
        check_ok(app)
        assert any("Tahun perlu diperiksa" in item.value for item in app.error)
        dispatch.assert_not_called()
