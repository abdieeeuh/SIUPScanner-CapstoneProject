"""Escaped visual fragments; native Streamlit owns interactions and state."""
from html import escape

import streamlit as st

MARK = '''<svg viewBox="0 0 40 40" fill="none" aria-hidden="true">
<rect x="1" y="1" width="38" height="38" rx="11" fill="currentColor"/>
<path d="M13 10h10l5 5v15H13z" stroke="white" stroke-width="1.8" stroke-linejoin="round"/>
<path d="M23 10v6h5M17 21h7M17 25h7" stroke="white" stroke-width="1.8" stroke-linecap="round"/>
<path d="M9 15v16a3 3 0 0 0 3 3h12" stroke="white" stroke-opacity=".55" stroke-width="1.8" stroke-linecap="round"/>
</svg>'''


def render_brand() -> None:
    st.markdown(f'<div class="av-brand"><span class="av-brand-mark">{MARK}</span>'
                '<span><strong>Arsip Vision</strong><small>RUANG KERJA ARSIP</small></span></div>',
                unsafe_allow_html=True)


def render_identity(user: dict) -> None:
    name = str(user.get('full_name') or 'Petugas')
    initials = ''.join(word[0] for word in name.split()[:2]).upper()
    role = 'Administrator' if user.get('role') == 'admin' else 'Petugas pengarsipan'
    st.markdown(f'<div class="av-identity"><span class="av-avatar">{escape(initials)}</span>'
                f'<span><strong>{escape(name)}</strong><small>{role}</small></span></div>',
                unsafe_allow_html=True)


def render_heading(user: dict) -> None:
    name = escape(str(user.get('full_name') or 'Petugas'))
    st.markdown('<div class="av-page-heading"><div><p class="av-eyebrow">DASHBOARD</p>'
                '<h1>Ruang kerja arsip</h1>'
                f'<p class="av-welcome">Selamat datang, <strong>{name}</strong>.</p></div>'
                '<span class="av-local-badge"><span aria-hidden="true"></span>Pemrosesan lokal</span></div>',
                unsafe_allow_html=True)


def render_box_summary(session: dict) -> None:
    stages = {'COLLECTING':'Pendataan', 'FINALIZED':'Siap dikirim', 'SUBMITTING':'Pengiriman batch',
              'RECONCILIATION':'Perlu rekonsiliasi', 'FINALIZING':'Menyiapkan rekap',
              'READY_TO_CLOSE':'Siap ditutup', 'CLOSED':'Selesai'}
    stage = 'Dijeda' if session['status'] == 'PAUSED' else stages.get(session.get('workflow_stage'), 'Pendataan')
    box, year = escape(str(session['box_number'])), escape(str(session['default_year']))
    st.markdown('<div class="av-box-summary"><div><p class="av-eyebrow">BOKS YANG SEDANG DIKERJAKAN</p>'
                f'<h2>Boks <span>{box}</span></h2><p>Tahun default <strong>{year}</strong>'
                ' <span aria-hidden="true">·</span> 1 record per hardfile</p></div>'
                f'<span class="av-stage">{stage}</span></div>', unsafe_allow_html=True)


def render_workflow_guide() -> None:
    st.markdown('''<ol class="av-workflow">
<li><span>01</span><div><strong>Upload hardfile</strong><p>Pembacaan berjalan otomatis setelah dokumen tersimpan.</p></div></li>
<li><span>02</span><div><strong>Periksa dan validasi</strong><p>Koreksi nama, alamat, tahun, dan kondisi bila diperlukan.</p></div></li>
<li><span>03</span><div><strong>Selesaikan satu boks</strong><p>Finalisasi data, lalu kirim batch ke Google Form.</p></div></li>
</ol>''', unsafe_allow_html=True)


def render_login_visual() -> None:
    st.markdown(f'''<section class="av-login-visual">
<div class="av-login-brand"><span class="av-brand-mark">{MARK}</span><strong>Arsip Vision</strong></div>
<p class="av-eyebrow">RUANG KERJA PENGARSIPAN</p>
<h1>Pendataan arsip,<br>lebih tertata.</h1>
<p class="av-login-description">Dari dokumen fisik ke data yang terverifikasi.
Satu hardfile, satu langkah lebih dekat ke boks yang selesai.</p>
<div class="av-document-art" aria-hidden="true"><div class="av-paper-back"></div>
<div class="av-paper"><div class="av-paper-top"><span>ARSIP PERUSAHAAN</span><b>SIUP</b></div>
<span class="av-paper-label">NAMA PERUSAHAAN</span><i class="av-paper-line"></i>
<span class="av-paper-label">ALAMAT PERUSAHAAN</span><i class="av-paper-line av-line-long"></i>
<i class="av-paper-line av-line-short"></i><div class="av-paper-seal">VERIFIKASI PETUGAS</div></div></div>
<p class="av-login-note">Pembacaan lokal <span aria-hidden="true">/</span> Validasi oleh petugas</p>
</section>''', unsafe_allow_html=True)
