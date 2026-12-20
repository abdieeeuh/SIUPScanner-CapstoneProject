"""Officer workspace: current box, honest progress, and one next action."""

from __future__ import annotations

import logging
import streamlit as st
from views.common import session_progress
from views.presentation import render_box_summary, render_heading, render_workflow_guide
from views.sessions import select_session


@st.cache_data(ttl=30, show_spinner=False)
def ai_status() -> dict:
    from modules.ai_client import get_ai_client

    return get_ai_client().health_check()


def _open_scanner() -> None:
    # Callbacks run before the sidebar's navigation widget is constructed.
    st.session_state['navigation'] = 'Scan Arsip'


def _reading_status() -> None:
    st.subheader('Pembacaan dokumen')
    try:
        with st.spinner('Memeriksa layanan lokal...'):
            status = ai_status()
    except Exception as exc:
        logging.getLogger('arsip_vision').warning('Pemeriksaan status pembacaan gagal (%s)', type(exc).__name__)
        status = {'available':False}
    if status.get('available'):
        st.success('Pembacaan lokal siap digunakan.')
        st.caption('Upload hardfile untuk memulai pembacaan otomatis.')
    else:
        st.warning('Layanan pembacaan belum siap. Anda tetap dapat memeriksa dan mengisi data secara manual.')
        st.caption('Hubungi administrator jika layanan belum pulih.')
    if status.get('message'):
        with st.expander('Detail layanan'):
            st.write(status['message'])


def _box_progress(session: dict, rows: list[dict]) -> None:
    progress = session_progress(session, rows)
    labels = [('Hardfile Tersimpan','total'), ('Sudah Divalidasi','validated'),
              ('Perlu Diperiksa','needs_validation'), ('Terkonfirmasi Google Form','confirmed')]
    with st.container(key='dashboard-metrics'):
        for column, (label, key) in zip(st.columns(4), labels):
            column.metric(label, progress[key])
    with st.container(border=True, key='dashboard-progress'):
        st.subheader('Progres pengerjaan')
        batch = session.get('submission_mode') == 'BOX_BATCH'
        if batch and session.get('workflow_stage') == 'COLLECTING':
            if progress['validation_progress'] is not None:
                st.progress(progress['validation_progress'],
                    text=f"{progress['validated']} tervalidasi dari estimasi {session['estimated_document_count']} hardfile")
            else:
                st.write(f"{progress['validated']} hardfile sudah divalidasi. Estimasi jumlah belum diisi.")
            if progress['validated_over_estimate']:
                st.info('Jumlah aktual melampaui estimasi. Boks tetap terbuka sampai petugas menyelesaikannya.')
            st.caption('Validasi menyimpan data lokal. Pengiriman Google Form dimulai setelah seluruh boks difinalisasi.')
        elif batch and progress['submission_progress'] is not None:
            st.progress(progress['submission_progress'],
                text=f"{progress['confirmed']} dari {progress['total']} pengiriman terkonfirmasi")
            st.caption('Nomor resmi dan rekap diselesaikan setelah seluruh pengiriman terkonfirmasi.')
        elif not batch:
            if progress['progress'] is not None:
                st.progress(progress['progress'],
                    text=f"{progress['confirmed']} terkonfirmasi dari estimasi {session['estimated_document_count']} hardfile")
            else:
                st.write(f"{progress['confirmed']} hardfile sudah terkonfirmasi.")
            st.caption('Sesi lama: nomor berkas bertambah setelah pengiriman hardfile dikonfirmasi.')
        durations = [float(row['inference_duration']) for row in rows
                     if row.get('inference_duration') is not None and row.get('google_form_status') != 'DISCARDED']
        if durations:
            st.caption(f'Rata-rata ekstraksi terukur: {sum(durations) / len(durations):.1f} detik.')


def render_dashboard(service, user: dict) -> None:
    render_heading(user)
    session = select_session(service, user)
    if session:
        rows = service.records(session['id'], user['id'])
        with st.container(border=True, key='dashboard-box'):
            render_box_summary(session)
            st.button('Lanjutkan Scan Arsip', type='primary', on_click=_open_scanner,
                      disabled=session['status'] != 'ACTIVE', key='dashboard-open-scanner')
        _box_progress(session, rows)
    left, right = st.columns([1.35, 1], gap='large')
    with left, st.container(border=True, key='dashboard-guide'):
        st.subheader('Alur kerja Anda')
        render_workflow_guide()
    with right, st.container(border=True, key='dashboard-reading'):
        _reading_status()
        if not user.get('google_form_officer'):
            st.warning('Mapping Petugas Google Form belum diatur. Hubungi administrator sebelum memulai sesi boks.')
