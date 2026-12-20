"""Officer-focused progress, backed by confirmed submissions."""

from __future__ import annotations

import streamlit as st
from views.sessions import render_progress, select_session
from views.common import CONFIRMED


@st.cache_data(ttl=30, show_spinner=False)
def ai_status() -> dict:
    from modules.ai_client import get_ai_client

    return get_ai_client().health_check()


def render_dashboard(service, user: dict) -> None:
    st.title(f"Selamat datang, {user['full_name']}")
    st.caption("Atur satu boks, validasi setiap hardfile, lalu kirim seluruh boks setelah datanya lengkap.")
    session = select_session(service, user)
    if session:
        rows = service.records(session["id"], user["id"])
        render_progress(session, rows)
        st.write(f"Tahun default: **{session['default_year']}** · Jumlah per hardfile: **1**")
        needs_check = sum(
            row.get("verification_status") != "TERVERIFIKASI"
            and row.get("google_form_status") not in {CONFIRMED, "DISCARDED"}
            for row in rows
        )
        st.caption(f"{needs_check} dokumen membutuhkan verifikasi.")
        durations = [
            float(row["inference_duration"]) for row in rows if row.get("inference_duration") is not None
        ]
        if durations:
            st.caption(f"Rata-rata ekstraksi terukur: {sum(durations) / len(durations):.1f} detik.")
        st.info(
            "Lanjutkan melalui menu Scan Arsip. Validasi langsung menyiapkan hardfile berikutnya. Google Form dikirim batch setelah finalisasi data boks."
        )
    status = ai_status()
    (st.success if status["available"] else st.warning)(status["message"])
    if not user.get("google_form_officer"):
        st.warning(
            "Mapping Petugas Google Form belum diatur. Anda tetap dapat menyiapkan draft lokal; minta administrator melengkapi mapping sebelum pengiriman."
        )
