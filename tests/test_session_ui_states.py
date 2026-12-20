"""Session boundaries: manual physical box IDs, durable resume and safe completion."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import pytest
from streamlit.testing.v1 import AppTest

USER = {"id": 9, "full_name": "Petugas Test"}


def box(**changes):
    return {
        "id": 7,
        "status": "ACTIVE",
        "submission_mode": "BOX_BATCH",
        "workflow_stage": "COLLECTING",
        "box_number": "00072",
        "default_year": "2015",
        "estimated_document_count": 1,
        "next_file_number": 1,
        **changes,
    }


def record(**changes):
    return {
        "id": 11,
        "verification_status": "TERVERIFIKASI",
        "google_form_status": "BATCH_READY",
        "tahun": "2015",
        "tingkat_perkembangan": "BAIK",
        **changes,
    }


@contextmanager
def page(name, session=None, records=None):
    session = session if session is not None else box()
    records = records if records is not None else [record()]
    service = Mock()
    service.sessions.return_value = []
    service.records.return_value = records
    service.start_session.return_value = {"id": 8}
    service.complete_session.return_value = {"id": 7}
    arguments = {
        "select_session": "service, user",
        "render_controls": "service, user, session, records",
        "render_progress": "session, records",
        "render_completion": "session, records",
    }[name]
    app = AppTest.from_string(
        f"""
import streamlit as st
from views import sessions
service=st.session_state['service']
user=st.session_state['user']
session=st.session_state['session']
records=st.session_state['records']
message=st.session_state.pop('flash_message', None)
if message:
    st.success(message)
else:
    st.session_state['result']=sessions.{name}({arguments})
""",
        default_timeout=10,
    )
    for key, value in {"service": service, "user": USER, "session": session, "records": records}.items():
        app.session_state[key] = value
    yield app, service


def button(app, label):
    return next(item for item in app.button if item.label == label)


def text(app, label):
    return next(item for item in app.text_input if item.label == label)


def checkbox(app, label):
    return next(item for item in app.checkbox if item.label == label)


def test_new_box_requires_manual_id_even_after_previous_numeric_box():
    previous = box(status="COMPLETED", workflow_stage="CLOSED", box_number="00072")
    with page("select_session") as (app, service), patch("views.sessions.render_completion") as completed:
        service.sessions.return_value = [previous]
        app.run()
        assert not app.exception
        assert text(app, "Nomor Boks").value == ""
        completed.assert_called_once_with(previous, [record()])
        text(app, "Nomor Boks").set_value("AZ-00003")
        text(app, "Tahun Default").set_value("2016")
        button(app, "Mulai Sesi Boks").click().run()
        assert not app.exception
        service.start_session.assert_called_once_with(
            9, "AZ-00003", "2016", estimated=None, condition=None, reconciled_next=None
        )
        assert app.session_state["active_session_id"] == 8
        assert any("Sesi boks disimpan" in item.value for item in app.success)


def test_old_box_sequence_requires_explicit_reconciliation_and_preserves_prefix():
    with page("select_session") as (app, service):
        app.run()
        text(app, "Nomor Boks").set_value("00039")
        text(app, "Tahun Default").set_value("2015")
        next(item for item in app.number_input if item.label.startswith("Estimasi Hardfile")).set_value(80)
        next(item for item in app.number_input if item.label.startswith("Nomor berkas berikutnya")).set_value(
            21
        )
        checkbox(app, "Saya telah merekonsiliasi urutan boks lama").check()
        next(item for item in app.selectbox if item.label == "Preset Tingkat Perkembangan").set_value("SOBEK")
        button(app, "Mulai Sesi Boks").click().run()
        assert not app.exception
        service.start_session.assert_called_once_with(
            9, "00039", "2015", estimated=80, condition="SOBEK", reconciled_next=21
        )


@pytest.mark.parametrize(
    "error,expected",
    [
        (ValueError("Boks sedang dikerjakan petugas lain"), "Boks sedang dikerjakan"),
        (RuntimeError("PRIVATE SQL"), "Operasi belum berhasil"),
    ],
)
def test_box_start_conflict_or_database_failure_keeps_input_for_correction(error, expected):
    with page("select_session") as (app, service):
        service.start_session.side_effect = error
        app.run()
        text(app, "Nomor Boks").set_value("00039")
        button(app, "Mulai Sesi Boks").click().run()
        assert not app.exception
        assert text(app, "Nomor Boks").value == "00039"
        assert any(expected in item.value for item in app.error)
        assert not any("PRIVATE SQL" in item.value for item in app.error)
        assert "active_session_id" not in app.session_state


def test_paused_session_resume_uses_persisted_id_without_creating_new_box():
    with page("select_session", session=box(status="PAUSED")) as (app, service):
        service.sessions.return_value = [box(status="PAUSED")]
        app.run()
        assert not app.exception
        assert not any(item.label == "Nomor Boks" for item in app.text_input)
        assert app.session_state["active_session_id"] == 7
        button(app, "Lanjutkan Sesi").click().run()
        assert not app.exception
        service.resume_session.assert_called_once_with(7, 9)
        service.start_session.assert_not_called()


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("failure", [False, True])
def test_default_change_is_session_action_and_keeps_old_documents_unchanged(legacy, failure):
    session = box(submission_mode="PER_RECORD" if legacy else "BOX_BATCH")
    rows = [record()]
    with page("render_controls", session=session, records=rows) as (app, service):
        if failure:
            service.update_defaults.side_effect = ValueError("Tahun default tidak valid")
        app.run()
        text(app, "Ubah Tahun Default untuk Berkas Berikutnya").set_value("2016")
        next(item for item in app.selectbox if item.label == "Preset Kondisi Berikutnya").set_value("RUSAK")
        button(app, "Simpan Default Sesi").click().run()
        assert not app.exception
        service.update_defaults.assert_called_once_with(7, 9, "2016", "RUSAK")
        service.save_corrections.assert_not_called()
        assert rows[0]["tahun"] == "2015"
        if failure:
            assert any("Tahun default tidak valid" in item.value for item in app.error)
        else:
            assert any(
                "sebelumnya tetap" in item.value or "sudah ada tetap" in item.value for item in app.success
            )


@pytest.mark.parametrize("failure", [False, True])
def test_pausing_batch_retains_durable_work_and_reports_failure(failure):
    with page("render_controls") as (app, service):
        if failure:
            service.pause_session.side_effect = ValueError("Sesi telah berubah")
        app.run()
        button(app, "Jeda Pengerjaan").click().run()
        assert not app.exception
        service.pause_session.assert_called_once_with(7, 9)
        service.discard_draft.assert_not_called()
        if failure:
            assert any("Sesi telah berubah" in item.value for item in app.error)
        else:
            assert any("Validasi yang tersimpan" in item.value for item in app.success)


@pytest.mark.parametrize("failure", [False, True])
def test_legacy_conversion_requires_service_clearance_before_batch(failure):
    with page("render_controls", session=box(submission_mode="PER_RECORD")) as (app, service):
        if failure:
            service.convert_to_box_batch.side_effect = ValueError("Masih ada pengiriman belum pasti")
        app.run()
        button(app, "Gunakan Alur Batch Boks").click().run()
        assert not app.exception
        service.convert_to_box_batch.assert_called_once_with(7, 9)
        service.finalize_box_data.assert_not_called()
        if failure:
            assert any("pengiriman belum pasti" in item.value for item in app.error)
        else:
            assert any("pengiriman batch boks" in item.value for item in app.success)


@pytest.mark.parametrize("unverified", [False, True])
def test_upload_resets_physical_completion_guard_and_unverified_cannot_finalize(unverified):
    rows = [record(verification_status="PERLU_DIPERIKSA" if unverified else "TERVERIFIKASI")]
    with page("render_controls", records=rows) as (app, service):
        app.session_state["finalize_physical:7"] = True
        app.session_state["reset_physical:7"] = True
        app.run()
        assert not app.exception
        assert app.checkbox(key="finalize_physical:7").value is False
        assert button(app, "Finalisasi Data Boks").disabled
        app.checkbox(key="finalize_physical:7").check().run()
        assert button(app, "Finalisasi Data Boks").disabled is unverified
        service.finalize_box_data.assert_not_called()


def test_finalize_conflict_preserves_selected_hardfile_and_physical_confirmation():
    with page("render_controls") as (app, service):
        service.finalize_box_data.side_effect = ValueError("Ada draft baru yang belum divalidasi")
        app.session_state["selected_record"] = 11
        app.run()
        app.checkbox(key="finalize_physical:7").check().run()
        button(app, "Finalisasi Data Boks").click().run()
        assert not app.exception
        assert any("Ada draft baru" in item.value for item in app.error)
        assert app.session_state["selected_record"] == 11
        service.finalize_box_data.assert_called_once_with(7, 9, physical_complete=True)


@pytest.mark.parametrize("failure", [False, True])
def test_legacy_completion_requires_physical_confirmation_and_reports_conflict(failure):
    rows = [record(google_form_status="SUBMISSION_CONFIRMED")]
    with page("render_controls", session=box(submission_mode="PER_RECORD"), records=rows) as (app, service):
        if failure:
            service.complete_session.side_effect = ValueError("Sesi memiliki record belum terselesaikan")
        app.session_state["selected_record"] = 11
        app.run()
        assert button(app, "Selesaikan Boks").disabled
        app.checkbox(key="complete:7").check().run()
        button(app, "Selesaikan Boks").click().run()
        assert not app.exception
        service.complete_session.assert_called_once_with(7, 9, physical_confirmed=True)
        if failure:
            assert any("belum terselesaikan" in item.value for item in app.error)
        else:
            assert app.session_state["completed_session"] == 7
            assert "selected_record" not in app.session_state


@pytest.mark.parametrize("legacy", [False, True])
def test_progress_above_estimate_does_not_complete_box(legacy):
    rows = [record(id=index, google_form_status="SUBMISSION_CONFIRMED") for index in range(2)]
    with page(
        "render_progress", session=box(submission_mode="PER_RECORD" if legacy else "BOX_BATCH"), records=rows
    ) as (app, service):
        app.run()
        assert not app.exception
        assert any("melampaui estimasi" in item.value for item in app.info)
        service.complete_session.assert_not_called()
        service.close_box_batch.assert_not_called()
        assert any(item.value == "00072" for item in app.metric)


def test_completion_download_failure_preserves_success_and_actual_calendar_duration():
    start = datetime(2026, 1, 1, 9)
    rows = [
        record(google_form_status="SUBMISSION_CONFIRMED"),
        record(id=12, tahun="2016", google_form_status="DRAFT"),
    ]
    with (
        page(
            "render_completion",
            session=box(
                submission_mode="PER_RECORD",
                status="COMPLETED",
                started_at=start,
                completed_at=start + timedelta(minutes=2),
            ),
            records=rows,
        ) as (app, _),
        patch("modules.excel_handler.dataframe_to_excel_bytes", side_effect=OSError("PRIVATE EXPORT")),
    ):
        app.run()
        assert not app.exception
        assert any("BOKS 00072 SELESAI" in item.value for item in app.success)
        assert any("2.0 menit" in item.value for item in app.caption)
        assert any("120.0 detik" in item.value for item in app.caption)
        assert any("Operasi belum berhasil" in item.value for item in app.error)
        assert not any("PRIVATE EXPORT" in item.value for item in app.error)
