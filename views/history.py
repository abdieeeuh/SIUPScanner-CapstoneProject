"""Complete, status-labelled exports and read-only historical records."""
from __future__ import annotations

from datetime import date
import json

import pandas as pd
import streamlit as st

from views.common import CONFIRMED, STATUS_LABELS, show_error

EXPORT_MAP = {
    "petugas": "PETUGAS", "uraian_informasi": "JENIS ARSIP / URAIAN INFORMASI", "alamat": "ALAMAT",
    "tahun": "TAHUN", "tingkat_perkembangan": "TINGKAT PERKEMBANGAN", "jumlah": "JUMLAH",
    "nomor_boks": "NOMOR BOKS", "nomor_berkas": "NOMOR BERKAS", "folder_arsip": "FOLDER_ARSIP",
}


def export_frame(records: list[dict]) -> pd.DataFrame:
    include_status = any(row.get("google_form_status") != CONFIRMED or not row.get("nomor_berkas") for row in records)
    columns = list(EXPORT_MAP.values()) + (["STATUS GOOGLE FORM"] if include_status else [])
    data = []
    for record in records:
        row = {label: record.get(key) if record.get(key) is not None else "" for key, label in EXPORT_MAP.items()}
        if include_status:
            status = record.get("google_form_status", "LEGACY_UNRECONCILED")
            row["STATUS GOOGLE FORM"] = ("Form terkonfirmasi; menunggu finalisasi nomor boks"
                                         if status == CONFIRMED and not record.get("nomor_berkas") else STATUS_LABELS.get(status, status))
        data.append(row)
    return pd.DataFrame(data, columns=columns)


def history_rows(user: dict) -> list[dict]:
    from modules.db_manager import get_arsip_records
    rows = get_arsip_records(limit=None)
    return rows if user["role"] == "admin" else [row for row in rows if row.get("user_id") == user["id"]]


def render_history(service, user: dict) -> None:
    from modules.excel_handler import dataframe_to_excel_bytes
    from views.scanner import recover_storage
    st.title("Riwayat Arsip")
    rows = history_rows(user)
    if not rows:
        st.info("Belum ada arsip yang dapat ditampilkan untuk akun ini.")
        return
    left, center, right = st.columns(3)
    box = left.selectbox("Nomor Boks", ["Semua"] + sorted({str(row["nomor_boks"]) for row in rows}))
    officer = center.selectbox("Petugas", ["Semua"] + sorted({str(row.get("petugas") or "") for row in rows}))
    year = right.selectbox("Tahun Dokumen", ["Semua"] + sorted({str(row.get("tahun") or "") for row in rows}))
    scope = st.selectbox("Status Arsip", ["Terkonfirmasi", "Semua (termasuk draft)", "Terverifikasi", "Menunggu Google Form", "Data lama"])
    dates = st.checkbox("Filter Tanggal Pengerjaan")
    period = st.date_input("Rentang Tanggal", value=(date.today(), date.today())) if dates else None
    keyword = st.text_input("Cari Nama Perusahaan atau Alamat", max_chars=200).casefold()
    filtered = []
    for row in rows:
        status = row.get("google_form_status", "LEGACY_UNRECONCILED")
        if box != "Semua" and row["nomor_boks"] != box:
            continue
        if officer != "Semua" and row.get("petugas") != officer:
            continue
        if year != "Semua" and str(row.get("tahun")) != year:
            continue
        if scope == "Terkonfirmasi" and (status != CONFIRMED or not row.get("nomor_berkas")):
            continue
        if scope == "Terverifikasi" and row.get("verification_status") != "TERVERIFIKASI":
            continue
        if scope == "Menunggu Google Form" and status not in {"VERIFIED", "BATCH_READY", "SUBMISSION_PENDING", "FORM_OPENED", "SUBMISSION_FAILED", "AUTO_QUEUED", "AUTO_SUBMITTING", "AUTO_UNCERTAIN"}:
            continue
        if scope == "Data lama" and status != "LEGACY_UNRECONCILED":
            continue
        if keyword and keyword not in f"{row.get('uraian_informasi')} {row.get('alamat')}".casefold():
            continue
        if period and len(period) == 2:
            created = row.get("created_at")
            try:
                day = created.date() if hasattr(created, "date") else date.fromisoformat(str(created)[:10])
            except (TypeError, ValueError):
                continue
            if not period[0] <= day <= period[1]:
                continue
        filtered.append(row)
    st.caption(f"{len(filtered)} hardfile sesuai filter. Ekspor mencakup seluruh hasil filter.")
    frame = export_frame(filtered)
    st.dataframe(frame, hide_index=True, use_container_width=True)
    try:
        data = dataframe_to_excel_bytes(frame)
        st.download_button("Unduh Rekap Excel", data, file_name="rekap_arsip.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    except Exception as exc:
        st.warning("Rekap belum dapat dibuat. Data MySQL tetap tersimpan. Muat ulang halaman untuk mencoba ekspor kembali.")
        show_error(exc)
    if not filtered:
        return
    index = st.selectbox("Lihat Detail Hardfile", list(range(len(filtered))), format_func=lambda index:
                         f"{filtered[index]['nomor_boks']} / {filtered[index].get('nomor_berkas') or 'draft'} · {filtered[index].get('uraian_informasi') or 'Belum dibaca'}")
    record = filtered[index]
    st.caption(STATUS_LABELS.get(record.get("google_form_status"), record.get("google_form_status", "Data lama")))
    if record.get("google_form_status") == CONFIRMED and record.get("nomor_berkas"):
        if record.get("draft_id") and "drafts" in str(record.get("folder_arsip") or "").replace("\\", "/").split("/"):
            st.warning("Nomor sudah final; folder original masih berada di area draft. Gunakan pemulihan lokasi di bawah. Data dan original tetap tersimpan.")
        st.caption(f"Konfirmasi: {record.get('confirmation_method')} · {record.get('submission_confirmed_at')}")
        if record.get("draft_id") and st.button("Periksa / Pulihkan Lokasi Dokumen"):
            try:
                recover_storage(service, user, record)
                st.success("Lokasi dokumen dan database sudah tersinkronisasi.")
            except Exception as exc:
                show_error(exc)
    if record.get("archive_session_id") and record.get("google_form_status") != CONFIRMED:
        st.info("Lanjutkan verifikasi atau rekonsiliasi submission melalui Scan Arsip pada sesi terkait.")
    if record.get('google_form_status') in {'AUTO_UNCERTAIN','AUTO_SUBMITTING','SUBMISSION_FAILED'}:
        with st.expander('Rekonsiliasi Pengiriman Otomatis'):
            from modules.form_dispatch import FormDispatch
            dispatcher=FormDispatch(service)
            job=dispatcher.latest(record['id'],user['id'])
            if job and job['status'] in {'UNCERTAIN','SUBMITTED','NOT_SENT'}:
                st.warning('Periksa status sebelum mengirim ulang. Konfirmasi manual dicatat sebagai konfirmasi petugas.')
                outcome=st.selectbox('Hasil Pemeriksaan',['Pilih hasil','Sudah terkirim','Dipastikan belum terkirim'])
                reason=st.text_input('Dasar Rekonsiliasi',max_chars=400)
                ack=st.checkbox('Saya telah memeriksa status pengiriman dan bertanggung jawab atas hasilnya')
                if st.button('Simpan Rekonsiliasi',disabled=not ack or outcome=='Pilih hasil' or len(reason.strip())<8):
                    try:
                        dispatcher.reconcile(record['id'],user['id'],'CONFIRMED' if outcome=='Sudah terkirim' else 'NOT_SENT',reason)
                        st.rerun()
                    except Exception as exc:
                        show_error(exc)
            else:
                st.info('Pengiriman masih menunggu worker atau belum memiliki percobaan otomatis. Jangan kirim ulang.')
    with st.expander("Hasil Awal AI untuk Audit"):
        try:
            st.json(json.loads(record.get("original_ai_output") or "[]"))
        except (ValueError, TypeError):
            st.caption("Tidak tersedia untuk record ini.")
        st.write({"Nama setelah verifikasi": record.get("uraian_informasi"), "Alamat setelah verifikasi": record.get("alamat")})
