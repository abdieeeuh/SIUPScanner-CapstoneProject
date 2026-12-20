"""Arsip Vision: local AI archive workstation, using existing MySQL/OCR modules.

Schema changes are explicit administrator operations: python -m migrations.migrate.
Run the existing application with: streamlit run app.py
"""
from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv
import streamlit as st

load_dotenv()
st.set_page_config(page_title="Arsip Vision", layout="wide", initial_sidebar_state="auto")
css = Path(__file__).resolve().parent / "assets/styles.css"
if css.is_file():
    st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)


def main() -> None:
    from views.login import current_user, logout, render_login
    from views.common import show_error
    if os.getenv("ARSIP_MAINTENANCE", "false").lower() in {"true", "1", "yes"}:
        st.info("Arsip Vision sedang dalam pemeliharaan. Silakan login kembali setelah administrator menyelesaikan pekerjaan.")
        return
    user = current_user()
    if user is None:
        render_login()
        return
    with st.sidebar:
        from views.presentation import render_brand, render_identity
        render_brand()
        render_identity(user)
        page = st.radio("Menu Utama", ["Dashboard", "Scan Arsip", "Riwayat Arsip", "Pengaturan"], key="navigation")
        st.caption("Dokumen diproses di server instansi. Pengiriman ke Google Form dilakukan setelah data boks siap.")
        if st.button("Keluar"):
            logout()
    if user.get("must_change_password"):
        from views.settings import password_form
        st.title("Perbarui Password Sementara")
        st.warning("Gunakan password pribadi sebelum mulai mengelola arsip. Setelah perubahan Anda perlu login kembali.")
        password_form(user)
        return
    if message := st.session_state.pop("flash_message", None):
        st.success(message)
    if message := st.session_state.pop("storage_warning", None):
        st.warning(message)
    try:
        from modules.archive_session_manager import ArchiveService
        from modules.db_manager import get_connection
        # Do not migrate/create users or change live data during Streamlit reruns.
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT version FROM schema_migrations WHERE version=4")
                if not cur.fetchone():
                    raise ValueError("Skema belum siap. Administrator perlu menjalankan migrasi database sesuai README.")
        service = ArchiveService()
        if page == "Dashboard":
            from views.dashboard import render_dashboard
            render_dashboard(service, user)
        elif page == "Scan Arsip":
            from views.scanner import render_scanner
            render_scanner(service, user)
        elif page == "Riwayat Arsip":
            from views.history import render_history
            render_history(service, user)
        else:
            from views.settings import render_settings
            render_settings(service, user)
    except Exception as exc:
        show_error(exc)


main()
