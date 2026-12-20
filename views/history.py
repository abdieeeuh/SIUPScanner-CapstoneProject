"""Complete, status-labelled exports and read-only historical records."""
from __future__ import annotations

from datetime import date
import json

import pandas as pd
import streamlit as st

from views.common import CONFIRMED, STATUS_LABELS, show_error
from modules.history_repository import query_archive_history, get_history_detail, export_history_records, SCOPES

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
    """Compatibility helper: one authorized page, never the entire database."""
    return query_archive_history(user["id"], {"scope": SCOPES[1]})["records"]


def render_history(service, user: dict) -> None:
    from modules.excel_handler import dataframe_to_excel_bytes
    from views.scanner import recover_storage
    st.title("Riwayat Arsip")
    left, center, right = st.columns(3)
    box = left.text_input("Nomor Boks", max_chars=64)
    officer = center.text_input("Petugas", max_chars=255)
    year = right.text_input("Tahun Dokumen", max_chars=4)
    scope = st.selectbox("Status Arsip", list(SCOPES))
    dates = st.checkbox("Filter Tanggal Pengerjaan")
    period = st.date_input("Rentang Tanggal", value=(date.today(), date.today())) if dates else None
    keyword = st.text_input("Cari Nama Perusahaan atau Alamat", max_chars=200)
    filters = {"nomor_boks": box, "petugas": officer, "tahun": year, "scope": scope, "keyword": keyword}
    if period and len(period) == 2:
        filters = {**filters, "start": period[0], "end": period[1]}
    page = int(st.number_input("Halaman", min_value=1, value=1, step=1))
    try:
        result = query_archive_history(user["id"], filters, page=page, page_size=50)
    except Exception as exc:
        show_error(exc)
        return
    filtered = result["records"]
    st.caption(f'{result["total"]} hardfile sesuai filter. Halaman {page}; maksimal 50 hardfile per halaman.')
    if not filtered:
        st.info("Belum ada arsip yang sesuai filter pada halaman ini.")
        return
    st.dataframe(export_frame(filtered), hide_index=True, use_container_width=True)
    if st.button("Siapkan Rekap Seluruh Hasil Filter"):
        try:
            data = dataframe_to_excel_bytes(export_frame(list(export_history_records(user["id"], filters))))
            st.download_button("Unduh Rekap Excel", data, file_name="rekap_arsip.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        except Exception as exc:
            st.warning("Rekap belum dapat dibuat. Data MySQL tetap tersimpan. Muat ulang halaman untuk mencoba ekspor kembali.")
            show_error(exc)
    index = st.selectbox("Lihat Detail Hardfile", list(range(len(filtered))), format_func=lambda index:
                         f"{filtered[index]['nomor_boks']} / {filtered[index].get('nomor_berkas') or 'draft'} · {filtered[index].get('uraian_informasi') or 'Belum dibaca'}")
    try:
        record = get_history_detail(user["id"], filtered[index]["id"])
    except Exception as exc:
        show_error(exc)
        return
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
