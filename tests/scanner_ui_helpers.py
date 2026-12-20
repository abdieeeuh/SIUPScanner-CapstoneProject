"""Synthetic archive fixtures and real Streamlit component harness for scanner tests."""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import Mock, patch
from streamlit.testing.v1 import AppTest

USER = {"id": 9, "full_name": "Petugas Test"}


def make_session(**changes):
    return {
        "id": 7,
        "status": "ACTIVE",
        "submission_mode": "BOX_BATCH",
        "workflow_stage": "FINALIZED",
        "box_number": "00072",
        "default_year": "2015",
        "estimated_document_count": 2,
        "next_file_number": 1,
        "recap_status": "PENDING",
        "restore_review_required": 0,
        **changes,
    }


def make_record(**changes):
    return {
        "id": 11,
        "archive_session_id": 7,
        "queue_order": 1,
        "petugas": "Petugas Test",
        "uraian_informasi": "PT TEST",
        "alamat": "Jl. Test No. 1",
        "tahun": "2015",
        "tingkat_perkembangan": "BAIK",
        "jumlah": 1,
        "nomor_boks": "00072",
        "nomor_berkas": None,
        "provisional_file_number": 1,
        "verification_status": "TERVERIFIKASI",
        "google_form_status": "BATCH_READY",
        "officer_form_mapping_snapshot": "Petugas Test",
        **changes,
    }


ARGS = {
    "render_box_batch": "service, user, session['id']",
    "_poll_processing": "records[0]['id'], user['id']",
    "_poll_submission": "service, user, session, records[0]['id']",
    "render_upload": "service, user, session",
    "render_verification": "service, user, session, records[0]",
    "render_submission": "service, user, session, records[0]",
    "_render_draft_controls": "service, user, session, records[0]",
    "render_document": "service, user, records[0]",
    "render_queue": "service, user, session, records",
    "render_scanner": "service, user",
}


@contextmanager
def component(name, *, session=None, records=None, fresh=USER):
    session = session if session is not None else make_session()
    records = records if records is not None else [make_record()]
    service = Mock()
    service.box_batch_status.return_value = (session, records)
    service.records.return_value = records
    service.duplicate_hints.return_value = {"exact_files": 0, "similar_metadata": 0}
    app = AppTest.from_string(
        f"""
import streamlit as st
from views import scanner
service=st.session_state['fixture_service']
user=st.session_state['fixture_user']
session=st.session_state['fixture_session']
records=st.session_state['fixture_records']
message=st.session_state.pop('flash_message',None)
if message:
    st.success(message)
elif st.session_state.get('session_token'):
    st.session_state['component_result']=scanner.{name}({ARGS[name]})
else:
    st.info('Login kembali untuk melanjutkan.')
""",
        default_timeout=10,
    )
    for key, value in {
        "fixture_service": service,
        "fixture_user": USER,
        "fixture_session": session,
        "fixture_records": records,
        "session_token": "synthetic-token",
    }.items():
        app.session_state[key] = value
    with patch("modules.auth_manager.validate_session_token", return_value=fresh):
        yield app, service


def button(app, label):
    return next(widget for widget in app.button if widget.label == label)


def check_ok(app):
    assert not app.exception
