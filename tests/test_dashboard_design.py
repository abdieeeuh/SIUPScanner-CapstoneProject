"""The homepage must guide real work without changing archive state."""
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from streamlit.testing.v1 import AppTest

USER = {'id': 7, 'full_name': 'Petugas Uji', 'role': 'petugas', 'google_form_officer': 'Petugas Uji'}
SESSION = {'id': 11, 'box_number': '00125', 'status': 'ACTIVE', 'default_year': '2015',
           'submission_mode': 'BOX_BATCH', 'workflow_stage': 'COLLECTING', 'estimated_document_count': 4}
ROWS = [
    {'id': 1, 'google_form_status': 'VERIFIED', 'verification_status': 'TERVERIFIKASI'},
    {'id': 2, 'google_form_status': 'EXTRACTED', 'verification_status': 'PERLU_DIPERIKSA'},
    {'id': 3, 'google_form_status': 'SUBMISSION_CONFIRMED', 'verification_status': 'TERVERIFIKASI'},
    {'id': 4, 'google_form_status': 'DISCARDED', 'verification_status': 'DIBATALKAN'},
]


def homepage(user=USER):
    service = Mock()
    service.records.return_value = ROWS
    service.sessions.return_value = []
    app = AppTest.from_string('''
import streamlit as st
from views.dashboard import render_dashboard
with st.sidebar:
    st.radio('Menu Utama', ['Dashboard','Scan Arsip','Riwayat Arsip','Pengaturan'], key='navigation')
render_dashboard(st.session_state['service'], st.session_state['user'])
''')
    app.session_state['service'] = service
    app.session_state['user'] = user
    return app, service


def test_homepage_counts_physical_records_and_opens_scan_through_existing_navigation():
    app, service = homepage()
    with (patch('views.dashboard.select_session', return_value=SESSION),
          patch('views.dashboard.ai_status', return_value={'available':True,'message':'Siap'})):
        app.run()
        assert not app.exception
        metrics = {metric.label: metric.value for metric in app.metric}
        assert metrics['Hardfile Tersimpan'] == '3'
        assert metrics['Sudah Divalidasi'] == '2'
        assert metrics['Perlu Diperiksa'] == '1'
        assert metrics['Terkonfirmasi Google Form'] == '1'
        next(button for button in app.button if button.label == 'Lanjutkan Scan Arsip').click().run()
    assert not app.exception and app.radio(key='navigation').value == 'Scan Arsip'
    service.verify_record.assert_not_called()
    service.finalize_box_data.assert_not_called()


def test_new_officer_still_starts_box_from_homepage():
    app, _ = homepage()
    with patch('views.dashboard.ai_status', return_value={'available':True,'message':'Siap'}):
        app.run()
    assert not app.exception
    assert any(field.label == 'Nomor Boks' for field in app.text_input)
    assert any(button.label == 'Mulai Sesi Boks' for button in app.button)


@pytest.mark.parametrize('paused', [True, False])
def test_reading_unavailable_preserves_progress_and_paused_session_boundary(paused):
    app, service = homepage()
    session = {**SESSION, 'status':'PAUSED' if paused else 'ACTIVE'}
    with (patch('views.dashboard.select_session', return_value=session),
          patch('views.dashboard.ai_status', side_effect=ConnectionError('PRIVATE DATABASE DETAILS'))):
        app.run()
    assert not app.exception and app.metric
    assert any('pembacaan' in warning.value.lower() for warning in app.warning)
    assert not any('PRIVATE' in message.value for message in app.markdown)
    assert next(button for button in app.button if button.label == 'Lanjutkan Scan Arsip').disabled is paused
    service.start_session.assert_not_called()


def test_identity_is_escaped_and_missing_mapping_does_not_claim_session_can_start():
    user = {**USER, 'full_name':'<img src=x onerror=alert(1)>', 'google_form_officer':None}
    app, _ = homepage(user)
    with (patch('views.dashboard.select_session', return_value=None),
          patch('views.dashboard.ai_status', return_value={'available':False,'message':'Layanan berhenti'})):
        app.run()
    assert not app.exception
    html = '\n'.join(message.value for message in app.markdown)
    assert '<img src=x' not in html and '&lt;img' in html
    assert any('Mapping Petugas' in warning.value for warning in app.warning)


def test_existing_per_record_session_keeps_confirmed_progress_instead_of_batch_validation():
    app, service = homepage()
    service.records.return_value = [ROWS[0], ROWS[2]]
    legacy = {**SESSION,'submission_mode':'PER_RECORD','estimated_document_count':2}
    with (patch('views.dashboard.select_session', return_value=legacy),
          patch('views.dashboard.ai_status', return_value={'available':True})):
        app.run()
    assert not app.exception
    progress = app.get('progress')[0].proto
    assert progress.value == 50 and 'terkonfirmasi' in progress.text
    assert not any('seluruh boks difinalisasi' in caption.value for caption in app.caption)


def test_stylesheet_keeps_lightweight_motion_and_reduced_motion_guard():
    css = (Path(__file__).resolve().parents[1] / 'assets/styles.css').read_text(encoding='utf-8')
    assert '@keyframes av-fade-up' in css
    assert '@keyframes av-pulse-dot' in css
    assert '@media (prefers-reduced-motion: reduce)' in css
    assert 'animation: none !important; transition: none !important;' in css
    assert css.rindex('@media (prefers-reduced-motion: reduce)') > css.rindex('@keyframes')
