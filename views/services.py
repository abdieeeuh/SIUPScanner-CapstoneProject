"""Preserved secondary archive loans and PDF reports, away from scanning."""
from __future__ import annotations

from datetime import date, timedelta
import streamlit as st

from views.common import CONFIRMED, show_error


def render_services(user: dict) -> None:
    from modules import db_manager as db
    from modules.pdf_reporter import build_berita_acara_pdf, build_boks_label_pdf
    if user["role"] != "admin":
        st.error("Menu ini memerlukan administrator.")
        return
    rows = [row for row in db.get_arsip_records(limit=None)
            if row.get("google_form_status") in {CONFIRMED, "LEGACY_UNRECONCILED"}]
    section = st.radio("Layanan Arsip", ["Peminjaman", "Laporan PDF"], horizontal=True)
    if section == "Peminjaman":
        if rows:
            labels = {row["id"]: f"{row['nomor_boks']} #{row['nomor_berkas']} · {row['uraian_informasi']}" for row in rows}
            with st.form("loan"):
                record = st.selectbox("Berkas Fisik", list(labels), format_func=labels.get)
                name = st.text_input("Nama Peminjam", max_chars=150)
                unit = st.text_input("Unit Peminjam", max_chars=150)
                due = st.date_input("Jatuh Tempo", value=date.today() + timedelta(days=7), min_value=date.today())
                notes = st.text_input("Catatan", max_chars=500)
                submitted = st.form_submit_button("Catat Peminjaman")
            if submitted:
                ok, message = db.create_peminjaman(record, name, unit, user["full_name"], due.isoformat(), notes)
                (st.success if ok else st.error)(message if ok else "Peminjaman belum dapat dicatat. Periksa data dan status berkas.")
        loans = db.list_peminjaman()
        st.dataframe(loans, hide_index=True, use_container_width=True)
        active = [row for row in loans if row["status"] == "DIPINJAM"]
        if active:
            record = st.selectbox("Peminjaman yang Dikembalikan", [row["id"] for row in active])
            if st.button("Catat Pengembalian"):
                ok, message = db.mark_peminjaman_returned(record)
                (st.success if ok else st.error)(message if ok else "Pengembalian belum dapat dicatat.")
    else:
        boxes = sorted({row["nomor_boks"] for row in rows})
        if not boxes:
            st.info("Belum ada arsip dengan nomor final untuk dibuatkan laporan.")
            return
        box = st.selectbox("Boks Laporan", boxes)
        selected = [row for row in rows if row["nomor_boks"] == box]
        if any(row.get("google_form_status") != CONFIRMED for row in selected):
            st.warning("Boks ini menyertakan arsip lama yang belum direkonsiliasi. Laporan bukan bukti pengiriman Google Form.")
        if st.button("Buat Label Boks PDF"):
            try:
                data = build_boks_label_pdf(box, selected, user["full_name"])
                st.download_button("Unduh Label Boks", data, file_name="label_boks.pdf", mime="application/pdf")
            except Exception as exc:
                show_error(exc)
        with st.form("berita_acara"):
            number = st.text_input("Nomor Berita Acara")
            unit = st.text_input("Unit Kerja")
            official = st.text_input("Nama Penandatangan")
            title = st.text_input("Jabatan Penandatangan")
            submitted = st.form_submit_button("Buat Berita Acara PDF")
        if submitted:
            try:
                data = build_berita_acara_pdf(box, selected, user["full_name"], official, title, unit, number)
                st.download_button("Unduh Berita Acara", data, file_name="berita_acara.pdf", mime="application/pdf")
            except Exception as exc:
                show_error(exc)
