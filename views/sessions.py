"""Persistent box setup and resumption; estimates never control completion."""

from __future__ import annotations

from collections import Counter
from datetime import date

import streamlit as st
from views.common import CONFIRMED, flash, session_progress, show_error


def select_session(service, user: dict, show_start: bool = True) -> dict | None:
    sessions = service.sessions(user["id"], include_completed=True)
    live = [row for row in sessions if row["status"] in {"ACTIVE", "PAUSED"}]
    active = live[0] if live else None
    if active:
        st.session_state["active_session_id"] = active["id"]
        st.caption(
            f"Sesi boks {active['box_number']} · {'Dijeda' if active['status'] == 'PAUSED' else 'Aktif'}"
        )
        if active["status"] == "PAUSED":
            st.info("Sesi ini dijeda. Seluruh draft dan status pengiriman tetap tersimpan.")
            if st.button("Lanjutkan Sesi", type="primary"):
                service.resume_session(active["id"], user["id"])
                flash("Sesi dilanjutkan.")
        return active
    st.session_state.pop("active_session_id", None)
    if not show_start:
        return None
    st.info("Mulai sesi boks untuk mengisi metadata satu kali selama pengerjaan boks.")
    previous = sessions[0] if sessions else {}
    with st.form("start_box"):
        box = st.text_input(
            "Nomor Boks",
            value="",
            max_chars=64,
            help="Masukkan nomor pada boks fisik sesuai alokasi Anda, termasuk leading zero. Nomor tidak dibuat otomatis.",
        )
        year = st.text_input("Tahun Default", value=str(date.today().year), max_chars=4)
        estimated = st.number_input("Estimasi Hardfile (0 jika belum diketahui)", min_value=0, step=1)
        condition = st.selectbox(
            "Preset Tingkat Perkembangan", ["Pilih per dokumen", "BAIK", "RUSAK", "SOBEK"]
        )
        with st.expander("Boks yang sudah berisi data lama"):
            st.caption(
                "Periksa arsip dan Google Form sebelumnya terlebih dahulu. Nomor lanjutan harus melebihi nomor lama."
            )
            reconcile = st.checkbox("Saya telah merekonsiliasi urutan boks lama")
            next_no = st.number_input("Nomor berkas berikutnya setelah rekonsiliasi", min_value=1, step=1)
        submitted = st.form_submit_button("Mulai Sesi Boks", type="primary")
    if submitted:
        try:
            row = service.start_session(
                user["id"],
                box,
                year,
                estimated=int(estimated) or None,
                condition=None if condition == "Pilih per dokumen" else condition,
                reconciled_next=int(next_no) if reconcile else None,
            )
            st.session_state["active_session_id"] = row["id"]
            st.session_state.pop("selected_record", None)
            flash("Sesi boks disimpan. Anda dapat melanjutkannya setelah login kembali.")
        except Exception as exc:
            show_error(exc)
    if previous.get("status") == "COMPLETED":
        render_completion(previous, service.records(previous["id"], user["id"]))
    return None


def render_progress(session: dict, records: list[dict]) -> None:
    progress = session_progress(session, records)
    if session.get("submission_mode") == "BOX_BATCH":
        cols = st.columns(5)
        cols[0].metric("Boks Aktif", session["box_number"])
        cols[1].metric("Hardfile Tersimpan", progress["total"])
        cols[2].metric("Tervalidasi", progress["validated"])
        cols[3].metric("Perlu Validasi", progress["needs_validation"])
        cols[4].metric("Terkonfirmasi Google Form", progress["confirmed"])
        if session.get("workflow_stage", "COLLECTING") == "COLLECTING":
            if progress["validation_progress"] is not None:
                st.progress(
                    progress["validation_progress"],
                    text=f"Validasi: {progress['validated']} dari estimasi {session['estimated_document_count']} hardfile",
                )
            if progress["validated_over_estimate"]:
                st.info(
                    "Jumlah aktual melampaui estimasi. Anda tetap dapat menambahkan hardfile; boks tidak ditutup otomatis."
                )
            st.caption(
                "Tervalidasi berarti tersimpan lokal dan diperiksa petugas. Google Form belum dikirim."
            )
        elif progress["submission_progress"] is not None:
            st.progress(
                progress["submission_progress"],
                text=f"Google Form: {progress['confirmed']} dari {progress['total']} submission terkonfirmasi",
            )
            st.caption("Nomor berkas resmi difinalisasi setelah seluruh submission boks terkonfirmasi.")
        return
    cols = st.columns(4)
    cols[0].metric("Boks Aktif", session["box_number"])
    cols[1].metric("Hardfile Terkonfirmasi", progress["confirmed"])
    cols[2].metric("Belum Terkonfirmasi", progress["pending"])
    cols[3].metric("Nomor Berikutnya", session["next_file_number"])
    if progress["progress"] is not None:
        estimate = session["estimated_document_count"]
        st.progress(progress["progress"], text=f"{progress['confirmed']} dari estimasi {estimate} hardfile")
    if progress["over_estimate"]:
        st.info("Jumlah aktual melampaui estimasi. Sesi tetap berjalan sampai Anda menyelesaikan boks.")


def render_controls(service, user: dict, session: dict, records: list[dict]) -> None:
    if session.get("submission_mode") != "BOX_BATCH":
        st.info(
            "Sesi ini memakai alur lama. Selesaikan status pengiriman yang belum pasti sebelum mengalihkannya ke pengiriman batch boks."
        )
        if st.button("Gunakan Alur Batch Boks", key=f"convert_batch:{session['id']}"):
            try:
                service.convert_to_box_batch(session["id"], user["id"])
                flash("Sesi menggunakan alur validasi per hardfile dan pengiriman batch boks.")
            except Exception as exc:
                show_error(exc)
        _render_legacy_controls(service, user, session, records)
        return
    if session["status"] != "ACTIVE" or session.get("workflow_stage") != "COLLECTING":
        return
    with st.expander("Pengaturan Sesi Boks"):
        with st.form(f"defaults:{session['id']}"):
            year = st.text_input(
                "Ubah Tahun Default untuk Berkas Berikutnya", value=session["default_year"], max_chars=4
            )
            choices = ["Pilih per dokumen", "BAIK", "RUSAK", "SOBEK"]
            preset = session.get("default_condition") or choices[0]
            condition = st.selectbox("Preset Kondisi Berikutnya", choices, index=choices.index(preset))
            changed = st.form_submit_button("Simpan Default Sesi")
        if changed:
            try:
                service.update_defaults(
                    session["id"], user["id"], year, None if condition == choices[0] else condition
                )
                flash("Default sesi diperbarui. Data hardfile sebelumnya tetap dipertahankan.")
            except Exception as exc:
                show_error(exc)
        if st.button("Jeda Pengerjaan"):
            try:
                service.pause_session(session["id"], user["id"])
                flash("Pengerjaan dijeda. Validasi yang tersimpan dapat dilanjutkan setelah login kembali.")
            except Exception as exc:
                show_error(exc)
    progress = session_progress(session, records)
    if progress["needs_validation"]:
        st.info(
            f"Masih ada {progress['needs_validation']} hardfile yang perlu divalidasi sebelum finalisasi data boks."
        )
    elif progress["total"]:
        st.success(
            "Seluruh hardfile tersimpan sudah tervalidasi. Tambahkan hardfile lagi jika masih ada, atau finalisasi data boks."
        )
    if st.session_state.pop(f"reset_physical:{session['id']}", False):
        st.session_state[f"finalize_physical:{session['id']}"] = False
    physical = st.checkbox("Seluruh hardfile fisik sudah didata", key=f"finalize_physical:{session['id']}")
    actual = st.number_input("Jumlah Hardfile Fisik Aktual (0 jika belum dihitung)", min_value=0,
                             step=1, key=f"actual_physical:{session['id']}")
    if physical:
        try:
            summary = service.finalization_summary(session['id'], user['id'], physical_count=int(actual) or None)
            if isinstance(summary, dict):
                st.write({key: summary[key] for key in ('box_number','total','validated','unfinished','provisional_numbers')})
                if not summary['originals_complete']:
                    st.warning("Original atau manifest belum lengkap. Periksa Riwayat Arsip sebelum finalisasi.")
                if summary['potential_duplicate_groups']:
                    st.warning("Terdapat file identik. Pastikan alasan pengecualian duplikat telah dicatat.")
                if not summary['physical_count_matches']:
                    st.warning("Jumlah hardfile fisik berbeda dari record tersimpan.")
        except Exception as exc:
            show_error(exc)
    st.caption(
        "Finalisasi membekukan data dan urutan. Pengiriman Google Form baru dimulai setelah tombol Kirim Boks ditekan."
    )
    if st.button(
        "Finalisasi Data Boks",
        disabled=not physical or not progress["total"] or progress["needs_validation"] > 0,
        key=f"finalize_box:{session['id']}",
    ):
        try:
            kwargs = {'physical_complete': physical}
            if actual:
                kwargs['physical_count'] = int(actual)
            service.finalize_box_data(session["id"], user["id"], **kwargs)
            st.session_state.pop("selected_record", None)
            flash("Data boks difinalisasi. Periksa ringkasan dan mulai pengiriman batch saat siap.")
        except Exception as exc:
            show_error(exc)


def _render_legacy_controls(service, user: dict, session: dict, records: list[dict]) -> None:
    if session["status"] != "ACTIVE":
        return
    with st.expander("Pengaturan Sesi Boks"):
        with st.form(f"defaults:{session['id']}"):
            year = st.text_input(
                "Ubah Tahun Default untuk Berkas Berikutnya", value=session["default_year"], max_chars=4
            )
            choices = ["Pilih per dokumen", "BAIK", "RUSAK", "SOBEK"]
            preset = session.get("default_condition") or choices[0]
            condition = st.selectbox("Preset Kondisi Berikutnya", choices, index=choices.index(preset))
            changed = st.form_submit_button("Simpan Default Sesi")
        if changed:
            try:
                service.update_defaults(
                    session["id"], user["id"], year, None if condition == choices[0] else condition
                )
                flash("Default sesi diperbarui. Data dokumen yang sudah ada tetap dipertahankan.")
            except Exception as exc:
                show_error(exc)
        if st.button("Jeda Pengerjaan"):
            service.pause_session(session["id"], user["id"])
            flash("Pengerjaan dijeda. Draft dan antrean tersimpan.")
        pending = sum(row.get("google_form_status") not in {CONFIRMED, "DISCARDED"} for row in records)
        if pending:
            st.warning(
                f"Masih ada {pending} hardfile belum tuntas. Selesaikan verifikasi dan konfirmasi pengirimannya."
            )
        physical = st.checkbox(
            "Seluruh hardfile fisik dalam boks telah selesai didata", key=f"complete:{session['id']}"
        )
        if st.button("Selesaikan Boks", disabled=pending > 0 or not physical):
            try:
                completed = service.complete_session(session["id"], user["id"], physical_confirmed=physical)
                st.session_state["completed_session"] = completed["id"]
                st.session_state.pop("selected_record", None)
                flash("Boks selesai. Rekap tersedia pada ringkasan dan Riwayat Arsip.")
            except Exception as exc:
                show_error(exc)


def render_completion(session: dict, records: list[dict]) -> None:
    from modules.excel_handler import dataframe_to_excel_bytes
    from views.history import export_frame

    records = [row for row in records if row.get("google_form_status") == CONFIRMED]
    st.success(f"BOKS {session['box_number']} SELESAI")
    render_progress(session, records)
    years = Counter(row.get("tahun", "-") for row in records)
    conditions = Counter(row.get("tingkat_perkembangan", "-") for row in records)
    left, right = st.columns(2)
    left.write({"Distribusi Tahun": dict(years)})
    right.write({"Tingkat Perkembangan": dict(conditions)})
    start, end = session.get("started_at"), session.get("completed_at")
    if start and end and hasattr(end - start, "total_seconds"):
        seconds = (end - start).total_seconds()
        st.caption(f"Durasi kalender sesi: {seconds / 60:.1f} menit. Termasuk waktu jeda.")
        if records:
            st.caption(f"Rata-rata durasi kalender per hardfile: {seconds / len(records):.1f} detik.")
    try:
        st.download_button(
            "Unduh Rekap Boks",
            dataframe_to_excel_bytes(export_frame(records)),
            file_name=f"rekap_boks_{session['id']}.xlsx",
        )
    except Exception as exc:
        show_error(exc)
