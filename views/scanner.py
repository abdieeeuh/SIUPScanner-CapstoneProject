"""Document-specific, persistent scan/verify/confirm workspace."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import uuid4

import streamlit as st

from views.common import (CONFIRMED, LOCKED, STATUS_LABELS, advance_document,
                          clear_record_widgets, flash, initialize_record_widgets, show_error)
from views.sessions import render_controls, render_progress, select_session


def stored_page_references(record: dict) -> list[dict]:
    """Keep page references rather than every decoded page in each user's RAM."""
    from modules.preprocessor import validate_document
    from modules.storage_manager import STORAGE_ROOT, check_storage_consistency
    root=Path(STORAGE_ROOT).resolve()
    folder=Path(record.get('folder_arsip') or '').resolve()
    if root not in folder.parents or not folder.is_dir() or check_storage_consistency(
            folder, draft_id=record.get('draft_id'), session_id=record.get('archive_session_id'),
            document_hash=record.get('file_sha256')):
        raise ValueError('Dokumen asli tidak tersedia atau integritasnya perlu diperiksa administrator.')
    manifest=json.loads((folder/'metadata.json').read_text(encoding='utf-8'))
    refs=[]
    for entry in manifest['documents']:
        path=(folder/entry['filename']).resolve()
        if folder not in path.parents:raise ValueError('Lokasi dokumen tidak valid.')
        info=validate_document(path.read_bytes(),path.name)
        refs.extend({'path':str(path),'page':index} for index in range(info['page_count']))
    return refs


def load_page_preview(reference: dict):
    from modules.preprocessor import load_document_pages
    path=Path(reference['path'])
    image=load_document_pages(path.read_bytes(),path.name,[reference['page']])[0]
    image.thumbnail((1600,1600))
    return image


def load_stored_pages(record: dict) -> list:
    """Legacy helper; processing workers load originals independently."""
    return [load_page_preview(ref) for ref in stored_page_references(record)]


def _add_groups(service, user: dict, session: dict, documents: list[tuple[str, bytes]], groups: list[int]) -> None:
    from modules.preprocessor import validate_document
    from modules.storage_manager import save_draft_documents
    if not documents:
        raise ValueError("Pilih dokumen terlebih dahulu.")
    if sum(len(raw) for _, raw in documents) > 100 * 1024 * 1024:
        raise ValueError("Total unggahan sekali proses maksimal 100 MB. Tambahkan hardfile secara bertahap.")
    # Validate all groups before persisting the first one.
    for name, raw in documents:
        validate_document(raw, name)
    fingerprint = hashlib.sha256(b"".join(
        hashlib.sha256(raw).digest() + str(group).encode()
        for (_, raw), group in zip(documents, groups))).hexdigest()
    pending = st.session_state.get("pending_upload")
    if not pending or pending["signature"] != fingerprint:
        pending = {"signature": fingerprint, "ids": {}}
        st.session_state["pending_upload"] = pending
    added = []
    for group in dict.fromkeys(groups):
        docs = [doc for doc, value in zip(documents, groups) if value == group]
        identifier = pending["ids"].setdefault(group, str(uuid4()))
        saved = save_draft_documents(session["id"], identifier, docs)
        record = service.create_draft(session["id"], user["id"], identifier,
                                      folder=saved["folder"], document_hash=saved["document_hash"], auto_process=True)
        added.append(record)
    st.session_state["selected_record"] = added[0]["id"]
    st.session_state[f"reset_physical:{session['id']}"] = True
    st.session_state.pop("pending_upload", None)
    st.session_state["upload_generation"] = st.session_state.get("upload_generation", 0) + 1
    flash(f"{len(added)} hardfile tersimpan. Pembacaan otomatis dijadwalkan; setiap hardfile tetap berjumlah 1.")


def render_upload(service, user: dict, session: dict) -> None:
    with st.expander("Upload Arsip / Tambah Hardfile ke Antrean", expanded=True):
        st.caption("Gabungkan foto yang berasal dari satu hardfile fisik. PDF multi-halaman dihitung sebagai satu hardfile.")
        generation = st.session_state.get("upload_generation", 0)
        tab_upload, tab_camera = st.tabs(["Unggah Foto / Scan / PDF", "Kamera"])
        with tab_upload:
            batch_grouping = st.toggle("Unggah beberapa hardfile sekaligus", key=f"batch_grouping:{session['id']}:{generation}")
            uploads = st.file_uploader("Pilih Dokumen", type=["jpg", "jpeg", "png", "pdf"],
                                       accept_multiple_files=True, key=f"upload:{session['id']}:{generation}")
            documents = [(item.name, item.getvalue()) for item in (uploads or [])]
            groups = [1] * len(documents)
            if len(documents) > 1 and batch_grouping:
                mode = st.radio("Pengelompokan Hardfile", ["Semua halaman milik satu hardfile", "Beberapa hardfile"],
                                key=f"group_mode:{generation}")
                if mode == "Beberapa hardfile":
                    st.caption("Berikan nomor grup sama untuk halaman dalam hardfile yang sama. Grup menentukan urutan awal antrean.")
                    groups = [int(st.number_input(f"Grup untuk {name}", min_value=1, value=index + 1,
                                                  step=1, key=f"group:{generation}:{index}"))
                              for index, (name, _) in enumerate(documents)]
            submit_groups = (st.button("Simpan Pengelompokan dan Baca Otomatis", disabled=not documents, type="primary")
                             if batch_grouping else bool(documents))
            if submit_groups:
                try:
                    _add_groups(service, user, session, documents, groups)
                except Exception as exc:
                    show_error(exc)
        with tab_camera:
            snapshot = st.camera_input("Foto hardfile", key=f"camera:{session['id']}:{generation}")
            if snapshot:
                try:
                    _add_groups(service, user, session, [("camera.jpg", snapshot.getvalue())], [1])
                except Exception as exc:
                    show_error(exc)


def _autosave(service, user: dict, record_id: int) -> None:
    from modules.auth_manager import validate_session_token
    # Callbacks run before the main script: recheck revocation at this boundary too.
    fresh = validate_session_token(st.session_state.get("session_token", ""))
    if not fresh or fresh["id"] != user["id"]:
        return
    prefix = f"record:{record_id}:"
    try:
        saved = service.save_corrections(record_id, user["id"],
                                 st.session_state[prefix + "company"], st.session_state[prefix + "address"],
                                 st.session_state[prefix + "year"], st.session_state[prefix + "condition"],
                                 expected_version=st.session_state.get(prefix + "version", 0))
        if isinstance(saved, dict):
            st.session_state[prefix + "version"] = saved['row_version']
        st.session_state[prefix + "save_error"] = ""
        st.session_state[prefix + "verified"] = False
    except ValueError as exc:
        st.session_state[prefix + "save_error"] = str(exc)
    except Exception:
        st.session_state[prefix + "save_error"] = "Perubahan belum tersimpan. Periksa koneksi database lalu coba simpan ulang."


def _verify_batch_record(service, user: dict, session: dict, record: dict, state) -> None:
    """Save one human verification and prepare the next upload, without network work."""
    prefix = f"record:{record['id']}:"
    service.verify_record(record['id'], user['id'], state[prefix + 'company'], state[prefix + 'address'],
                          state[prefix + 'year'], state[prefix + 'condition'],
                          expected_version=state.get(prefix + 'version', record.get('row_version', 0)))
    advance_document(state, service.records(session['id'], user['id']), skip_verified=True)
    state[f"return_to_validation:{session['id']}"] = True


def _process(service, user: dict, record: dict, preprocess_mode: str, options=None) -> None:
    """Enqueue only; OCR/Gemma run in the separate persistent worker process."""
    from modules.processing_queue import ProcessingQueue
    queue = ProcessingQueue()
    job = queue.enqueue(record['id'], user['id'], mode='ocr', preprocess_mode=preprocess_mode, options=options)
    st.session_state[f"processing_watch:{record['id']}"] = job['id']
    flash("Pembacaan masuk antrean lokal. Anda dapat memeriksa hardfile lain sambil menunggu.")


@st.fragment(run_every="2s")
def _poll_processing(record_id: int, user_id: int) -> None:
    from modules.auth_manager import validate_session_token
    from modules.processing_queue import ProcessingQueue
    fresh = validate_session_token(st.session_state.get('session_token', ''))
    if not fresh or fresh['id'] != user_id or fresh.get('must_change_password'):
        st.session_state.pop('session_token', None)
        st.rerun(scope="app")
    queue = ProcessingQueue()
    try:
        job = queue.latest(record_id, user_id)
        if not job:
            return
        if job['status'] == 'DEFERRED':
            st.info("Draft tersimpan aman. Pembacaan otomatis menunggu kapasitas antrean; Anda dapat melanjutkan hardfile lain.")
            return
        if job['status'] == 'QUEUED':
            st.info(f"Menunggu giliran pembacaan · {int(job.get('waiting_seconds') or 0)} detik. Antrean menunggu: {job.get('global_pending', 0)} pekerjaan.")
        elif job['status'] == 'RUNNING':
            st.info("AI lokal sedang membaca hardfile ini. Anda dapat memeriksa hardfile lain.")
        if job['status'] in {'QUEUED', 'RUNNING'}:
            if not job.get('worker_online'):
                st.warning("Worker pembacaan belum terdeteksi. Draft dan antrean tetap tersimpan; hubungi administrator.")
            if st.button("Batalkan Pembacaan", key=f"cancel_processing:{job['id']}"):
                queue.cancel(job['id'], user_id)
                st.rerun(scope="app")
        else:
            seen_key = f"processing_seen:{record_id}"
            if st.session_state.get(seen_key) != job['id']:
                st.session_state[seen_key] = job['id']
                st.session_state.pop(f"processing_watch:{record_id}", None)
                if job['status'] == 'SUCCEEDED':
                    if not st.session_state.get(f'record:{record_id}:save_error'):
                        clear_record_widgets(st.session_state, record_id)
                    st.session_state['flash_message'] = "Pembacaan selesai. Periksa hasil dengan dokumen asli sebelum verifikasi."
                elif job['status'] == 'STALE':
                    st.session_state['flash_message'] = "Data telah diubah selama AI membaca. Koreksi Anda dipertahankan; hasil AI tidak menimpanya."
                st.rerun(scope="app")
            if job['status'] == 'FAILED':
                st.warning(job.get('failure_reason') or "Pembacaan belum berhasil. Proses ulang atau isi manual.")
    except Exception as exc:
        show_error(exc)


def render_document(service, user: dict, record: dict) -> None:
    from modules.preprocessor import PREPROCESS_MODES, image_quality_warnings, rotate_image
    from modules.processing_queue import ProcessingQueue
    prefix = f"record:{record['id']}:"
    # Discard the obsolete selector value from sessions opened before OCR-only deployment.
    st.session_state.pop(prefix + "mode", None)
    try:
        if prefix + "pages" not in st.session_state:
            st.session_state[prefix + "pages"] = stored_page_references(record)
        pages = st.session_state[prefix + "pages"]
    except Exception as exc:
        show_error(exc)
        return
    page = st.selectbox("Halaman Dokumen Asli", list(range(len(pages))),
                        format_func=lambda index: f"Halaman {index + 1} dari {len(pages)}", key=prefix + "page")
    preview_angle = st.select_slider("Rotasi Pratinjau", options=[0, 90, 180, 270], key=prefix + "preview_angle")
    if st.session_state.get(prefix+'preview_index')!=page or prefix+'preview' not in st.session_state:
        st.session_state[prefix+'preview']=load_page_preview(pages[page])
        st.session_state[prefix+'preview_index']=page
    preview_source=st.session_state[prefix+'preview']
    preview = rotate_image(preview_source, preview_angle) if preview_angle else preview_source
    st.image(preview, caption="Dokumen asli · klik ikon layar penuh untuk memperbesar", use_container_width=True)
    for warning in image_quality_warnings(preview_source):
        st.warning(warning)
    if record["google_form_status"] in LOCKED or record["google_form_status"] == CONFIRMED:
        return
    with st.expander("Penyesuaian Gambar (Opsional)"):
        selected = st.multiselect("Halaman yang Diproses", list(range(len(pages))), default=list(range(len(pages))),
                                  format_func=lambda index: f"Halaman {index + 1}", key=prefix + "selected_pages")
        prep = st.selectbox("Kondisi Gambar", list(PREPROCESS_MODES),
                            format_func=lambda key: PREPROCESS_MODES[key]["label"], key=prefix + "prep")
        rotation = st.select_slider("Rotasi untuk Pembacaan", options=[0, 90, 180, 270], key=prefix + "rotation")
        deskew = st.checkbox("Luruskan Kemiringan", key=prefix + "deskew")
        crop = st.slider("Potong Margin untuk Pembacaan (%)", 0, 25, 0, key=prefix + "crop")
        st.caption("Penyesuaian hanya digunakan untuk pembacaan. Dokumen asli tetap utuh.")
    queue = ProcessingQueue()
    latest = queue.latest(record['id'], user['id'])
    active = latest is not None and latest['status'] in {'DEFERRED', 'QUEUED', 'RUNNING'}
    st.caption("Pembacaan menggunakan RapidOCR + Gemma lokal.")
    if st.button("Proses Ulang",
                 disabled=not selected or active,
                 type="secondary" if record.get("extraction_method") or record["google_form_status"] == "VERIFIED" else "primary", key=prefix + "process"):
        try:
            _process(service, user, record, prep,
                     options={'pages': list(selected), 'rotation': rotation, 'deskew': deskew, 'crop': crop})
        except Exception as exc:
            show_error(exc)
    if latest and (active or st.session_state.get(f"processing_seen:{record['id']}") != latest['id']):
        _poll_processing(record['id'], user['id'])
    elif latest and latest['status'] == 'FAILED':
        st.warning(latest.get('failure_reason') or "Pembacaan belum berhasil. Proses ulang atau isi manual.")


def render_verification(service, user: dict, session: dict, record: dict) -> None:
    prefix = f"record:{record['id']}:"
    status = record["google_form_status"]
    initialize_record_widgets(st.session_state, record)
    st.subheader("Periksa Data Hardfile")
    st.caption(STATUS_LABELS.get(status, status))
    locked = status in LOCKED or status == CONFIRMED
    args = (service, user, record["id"])
    st.text_input("Nama Perusahaan", key=prefix + "company", disabled=locked,
                   on_change=_autosave, args=args, max_chars=2000)
    st.text_area("Alamat Perusahaan", key=prefix + "address", disabled=locked,
                  on_change=_autosave, args=args, max_chars=10000, height=130)
    st.text_input("Tahun Dokumen", key=prefix + "year", max_chars=4, disabled=locked,
                   on_change=_autosave, args=args, help="Mengubah tahun dokumen ini tidak mengubah tahun default sesi.")
    st.selectbox("Tingkat Perkembangan", ["BAIK", "RUSAK", "SOBEK"], key=prefix + "condition", disabled=locked,
                   on_change=_autosave, args=args)
    st.caption("Perubahan disimpan saat field selesai diedit. Periksa pesan penyimpanan sebelum melanjutkan.")
    if st.session_state.get(prefix + "save_error"):
        st.error(st.session_state[prefix + "save_error"])
        if st.button("Muat Versi Terbaru dari Database", key=prefix + "reload"):
            clear_record_widgets(st.session_state, record['id'])
            st.rerun()
    number = record.get("nomor_berkas") or record.get("provisional_file_number")
    st.write(f"**Petugas:** {record.get('petugas') or user['full_name']}")
    st.write(f"**Boks:** {session['box_number']} · **Jumlah:** 1")
    if number:
        st.write(f"**Nomor berkas {'final' if status == CONFIRMED else 'sementara'}:** {number}")
    elif session.get("submission_mode") == "BOX_BATCH":
        st.caption(f"Urutan hardfile dalam boks: {record['queue_order']}. Nomor berkas disiapkan saat finalisasi data boks.")
    else:
        st.caption(f"Nomor berikutnya di sesi: {session['next_file_number']}. Dialokasikan sesuai urutan pengiriman.")
    if not record.get("officer_form_mapping_snapshot") and not user.get("google_form_officer"):
        st.warning("Mapping Petugas belum tersedia. Draft dapat diverifikasi; pengiriman menunggu administrator.")
    try:
        metadata = json.loads(record.get("extraction_metadata") or "{}")
    except (TypeError, ValueError):
        metadata = {}
    if metadata.get("conflicts"):
        st.warning("Hasil pembacaan memuat data berbeda. Bandingkan hasil awal dengan dokumen asli.")
    for warning in metadata.get("warnings", st.session_state.get(f"ai_warnings:{record['id']}", [])):
        st.warning(warning)
    if record.get("extraction_method") == "manual":
        st.warning("Data belum berhasil dibaca dengan OCR + Gemma. Periksa dokumen asli dan isi data secara manual.")
    elif record.get("extraction_method") in {"regex", "empty"}:
        st.warning("Pembacaan cadangan digunakan. Periksa setiap kolom atau isi secara manual.")
    if not st.session_state[prefix + "company"] or not st.session_state[prefix + "address"]:
        st.warning("Nama perusahaan dan alamat wajib dilengkapi sebelum verifikasi.")
    with st.expander("Bandingkan Hasil Awal dan Teks Pembacaan"):
        try:
            original = json.loads(record.get("original_ai_output") or "[]")
            st.json(original)
        except (ValueError, TypeError):
            st.caption("Belum ada hasil AI tersimpan.")
        st.text(record.get("ocr_text") or "Belum ada teks OCR.")
    if session.get("submission_mode") == "BOX_BATCH":
        if not locked:
            checked = st.checkbox("Saya telah memeriksa data dengan dokumen asli, termasuk tahun dan kondisi fisik", key=prefix + "verified")
            if st.button("Simpan Validasi dan Lanjut Hardfile", disabled=not checked, type="primary", key=prefix + "verify"):
                try:
                    _verify_batch_record(service, user, session, record, st.session_state)
                    flash("Validasi tersimpan. Siap untuk hardfile berikutnya; Google Form belum dikirim.")
                except Exception as exc:
                    show_error(exc)
        st.caption("Pengiriman Google Form dilakukan setelah seluruh hardfile boks tervalidasi dan data boks difinalisasi.")
        _render_draft_controls(service, user, session, record)
        return
    if not locked:
        from modules.form_dispatch import configured_transport
        automatic = configured_transport()
        if automatic:
            st.info("Setelah verifikasi, metadata akan dikirim otomatis ke Google Form. Nama perusahaan mengisi JENIS ARSIP / URAIAN INFORMASI.")
        verified = st.checkbox("Saya telah memeriksa data dengan dokumen asli, termasuk tahun dan kondisi fisik", key=prefix + "verified")
        if st.button("Verifikasi dan Kirim Google Form" if automatic else "Verifikasi Data", disabled=not verified, type="secondary" if status == "VERIFIED" else "primary", key=prefix + "verify"):
            try:
                service.verify_record(record["id"], user["id"], st.session_state[prefix + "company"],
                                      st.session_state[prefix + "address"], st.session_state[prefix + "year"],
                                      st.session_state[prefix + "condition"],
                                      expected_version=st.session_state.get(prefix + 'version', record.get('row_version', 0)))
                if automatic:
                    from modules.form_dispatch import FormDispatch
                    FormDispatch(service).enqueue(record["id"], user["id"])
                    flash("Data terverifikasi. Pengiriman otomatis masuk antrean; nomor belum bertambah sampai ada bukti berhasil.")
                flash("Data terverifikasi dan tersimpan lokal. Siapkan Google Form saat koneksi tersedia.")
            except Exception as exc:
                show_error(exc)
    render_submission(service, user, session, record)


def recover_storage(service, user: dict, record: dict) -> None:
    from modules.storage_manager import finalize_draft_documents
    final = finalize_draft_documents(record["archive_session_id"], record["draft_id"],
                                     record["nomor_boks"], record["nomor_berkas"])
    service.update_storage(record["id"], user["id"], str(final))



@st.fragment(run_every="2s")
def _poll_submission(service, user: dict, session: dict, record_id: int) -> None:
    from modules.auth_manager import validate_session_token
    from modules.form_dispatch import FormDispatch
    fresh=validate_session_token(st.session_state.get("session_token", ""))
    if not fresh or fresh["id"]!=user["id"]:
        st.warning("Sesi login berakhir. Silakan login kembali untuk melanjutkan.")
        return
    dispatcher=FormDispatch(service)
    job=dispatcher.latest(record_id,user["id"])
    if not job:
        st.warning("Antrean pengiriman belum tersedia. Hubungi administrator.")
        return
    if job['status']=='SUBMITTED':
        try:
            dispatcher.finalize(job['id'])
        except ValueError as exc:
            st.warning(str(exc))
            return
        advance_document(st.session_state,service.records(session['id'],user['id']))
        st.session_state['flash_message']='Pengiriman berhasil dikonfirmasi. Siap berkas berikutnya.'
        st.rerun(scope="app")
    elif job['status'] in {'UNCERTAIN','NOT_SENT'}:
        st.warning("Status pengiriman belum pasti. Sistem tidak mengirim ulang. Nomor berkas dipertahankan; hubungi administrator untuk rekonsiliasi.")
        with st.expander("Catat Hasil Rekonsiliasi"):
            outcome=st.selectbox("Hasil Pemeriksaan Pengiriman",['Pilih hasil','Sudah berhasil terkirim','Dipastikan belum terkirim'],key=f"auto_outcome:{record_id}")
            reason=st.text_input("Dasar Pemeriksaan",key=f"auto_evidence:{record_id}",max_chars=400)
            checked=st.checkbox("Saya telah memeriksa status pengiriman dan bertanggung jawab atas konfirmasi ini",key=f"auto_ack:{record_id}")
            if st.button("Simpan Hasil Rekonsiliasi",disabled=not checked or outcome=='Pilih hasil' or len(reason.strip())<8,key=f"auto_reconcile:{record_id}"):
                try:
                    dispatcher.reconcile(record_id,user['id'],'CONFIRMED' if outcome=='Sudah berhasil terkirim' else 'NOT_SENT',reason)
                    st.rerun(scope='app')
                except Exception as exc:
                    show_error(exc)
        if st.button("Periksa Status Lagi",key=f"check_auto:{record_id}"):
            st.rerun(scope="app")
    else:
        st.info("Metadata terverifikasi menunggu worker pengiriman." if job['status']=='QUEUED' else "Browser sedang mengirim metadata ke Google Form. Jangan kirim ulang dari tab lain.")
        st.caption("Dokumen asli tidak dikirim. Hanya delapan metadata Google Form yang digunakan.")


def render_submission(service, user: dict, session: dict, record: dict) -> None:
    from modules.google_form_handler import build_prefilled_url, copy_payload
    status = record["google_form_status"]
    record_id = record["id"]
    if status in {"AUTO_QUEUED", "AUTO_SUBMITTING", "AUTO_UNCERTAIN"}:
        _poll_submission(service, user, session, record_id)
        return
    if status == CONFIRMED:
        method = record.get("confirmation_method")
        if method == "BROWSER_CONFIRMED":
            st.success("Browser melihat halaman konfirmasi Google Form. Tidak tersedia ID respons API.")
        elif method == "APPS_SCRIPT_CONFIRMED":
            st.success("Google Form menerima data dan mengembalikan ID respons.")
        else:
            st.success("Pengiriman dikonfirmasi oleh petugas; tidak ada bukti respons remote otomatis.")
        if st.button("Lanjut Berkas Berikutnya", key=f"next:{record_id}"):
            advance_document(st.session_state, service.records(session["id"], user["id"]))
            st.rerun()
        return
    if record.get("verification_status") == "TERVERIFIKASI" and status not in LOCKED:
        if st.button("Siapkan Google Form", type="primary", key=f"prepare:{record_id}"):
            try:
                service.prepare_submission(record_id, user["id"])
                flash("Form siap. Periksa kembali data dan kirim di halaman Google Form.")
            except Exception as exc:
                show_error(exc)
    if status in LOCKED:
        st.warning("Pengiriman belum terselesaikan. Periksa Google Form sebelum mencoba ulang agar tidak terjadi duplikasi.")
        if record.get("failure_reason"):
            st.info(record["failure_reason"])
        try:
            url = build_prefilled_url(record)
            if status != "FORM_OPENED":
                if st.button("Buka Google Form", type="primary", key=f"open:{record_id}"):
                    service.prepare_submission(record_id, user["id"])
                    service.mark_form_opened(record_id, user["id"])
                    st.rerun()
            else:
                st.link_button("Buka Google Form untuk Review dan Kirim", url, type="primary")
                st.caption("Membuka tautan tidak membuktikan pengiriman berhasil. Hanya metadata terverifikasi yang ada pada tautan.")
                submitted = st.checkbox("Saya telah menekan Kirim dan melihat konfirmasi berhasil pada Google Form", key=f"remote_ok:{record_id}")
                with st.form(f"confirm:{record_id}"):
                    confirmed = st.form_submit_button("Konfirmasi Berhasil Diinput", disabled=not submitted)
                if confirmed and submitted:
                    result = service.confirm_submission(record_id, user["id"])
                    try:
                        recover_storage(service, user, result)
                    except Exception:
                        st.session_state["storage_warning"] = "Pengiriman telah dikonfirmasi. Pemindahan folder perlu dicoba ulang melalui Riwayat Arsip; dokumen asli tetap tersimpan."
                    advance_document(st.session_state, service.records(session["id"], user["id"]))
                    flash("Hardfile terkonfirmasi. Antrean siap untuk hardfile berikutnya.")
        except Exception as exc:
            show_error(exc)
        with st.expander("Pengiriman Gagal / Status Belum Pasti"):
            reason = st.text_input("Keterangan Kendala", key=f"reason:{record_id}", max_chars=1000)
            if st.button("Catat Kendala Pengiriman", key=f"fail:{record_id}"):
                service.fail_submission(record_id, user["id"], reason or "Status pengiriman perlu diperiksa petugas.")
                flash("Kendala dicatat. Nomor sementara dipertahankan.")
            st.caption("Jika form telah masuk tetapi konfirmasi lokal terputus, buka kembali sesi, periksa respons yang ada, lalu konfirmasikan. Sistem tidak mengirim ulang secara otomatis.")
    if status in LOCKED:
        with st.expander("Rekonsiliasi: Data Dipastikan Belum Terkirim"):
            checked = st.checkbox("Saya sudah memeriksa dan memastikan respons ini belum masuk ke Google Form", key=f"not_sent:{record_id}")
            reason = st.text_input("Alasan Rekonsiliasi", key=f"reconcile_reason:{record_id}", max_chars=500)
            if st.button("Buka Kembali Data untuk Koreksi", disabled=not checked or not reason.strip(), key=f"reconcile:{record_id}"):
                try:
                    service.reset_submission(record_id, user["id"], checked, reason)
                    clear_record_widgets(st.session_state, record_id)
                    flash("Data dapat diperiksa kembali. Nomor sesi belum bertambah.")
                except Exception as exc:
                    show_error(exc)
    elif status != CONFIRMED:
        with st.expander("Perbaikan Mapping / Batalkan Draft"):
            if st.button("Perbarui Mapping dari Akun", key=f"refresh_mapping:{record_id}"):
                try:
                    service.refresh_officer_mapping(record_id, user["id"])
                    flash("Mapping diperbarui. Verifikasi kembali data sebelum pengiriman.")
                except Exception as exc:
                    show_error(exc)
            reason = st.text_input("Alasan Pembatalan Draft", key=f"discard_reason:{record_id}", max_chars=500)
            checked = st.checkbox("Draft ini salah unggah dan belum pernah dikirim", key=f"discard_ok:{record_id}")
            if st.button("Batalkan Draft", disabled=not checked or not reason.strip(), key=f"discard:{record_id}"):
                try:
                    service.discard_draft(record_id, user["id"], reason)
                    advance_document(st.session_state, service.records(session["id"], user["id"]))
                    flash("Draft dibatalkan secara tercatat. Dokumen asli dan histori tetap tersimpan.")
                except Exception as exc:
                    show_error(exc)
    with st.expander("Salin Data untuk Pengisian Manual"):
        st.code(copy_payload(record), language=None)
        st.caption("Gunakan ikon salin. Pastikan setiap field form terisi sebelum menekan Kirim.")


def _render_draft_controls(service, user: dict, session: dict, record: dict) -> None:
    with st.expander("Perbaikan Mapping / Batalkan Draft"):
        if st.button("Perbarui Mapping dari Akun", key=f"refresh_mapping:{record['id']}"):
            try:
                service.refresh_officer_mapping(record['id'], user['id'])
                clear_record_widgets(st.session_state, record['id'])
                flash("Mapping diperbarui. Periksa dan validasi kembali hardfile ini.")
            except Exception as exc:
                show_error(exc)
        reason = st.text_input("Alasan Pembatalan Draft", key=f"discard_reason:{record['id']}", max_chars=500)
        checked = st.checkbox("Draft ini salah unggah dan belum pernah dikirim", key=f"discard_ok:{record['id']}")
        if st.button("Batalkan Draft", disabled=not checked or not reason.strip(), key=f"discard:{record['id']}"):
            try:
                service.discard_draft(record['id'], user['id'], reason)
                advance_document(st.session_state, service.records(session['id'], user['id']), skip_verified=True)
                flash("Draft dibatalkan secara tercatat. Dokumen asli dan histori tetap tersimpan.")
            except Exception as exc:
                show_error(exc)


def _restore_review(service, user: dict, session: dict) -> bool:
    if not session.get('restore_review_required'):
        return False
    st.warning("Boks ini dipulihkan dari backup. Periksa status Google Form sebelum melanjutkan pendataan atau pengiriman.")
    checked = st.checkbox("Saya telah memeriksa status boks setelah pemulihan", key=f"restore_checked:{session['id']}")
    reason = st.text_input("Dasar Pemeriksaan Pemulihan", key=f"restore_reason:{session['id']}", max_chars=400)
    if st.button("Konfirmasi Pemeriksaan Pemulihan", disabled=not checked or len(reason.strip()) < 8, key=f"restore_ack:{session['id']}"):
        try:
            service.acknowledge_restored_box(session['id'], user['id'], reason)
            flash("Pemeriksaan pemulihan tercatat. Submission yang belum pasti tetap perlu direkonsiliasi per record.")
        except Exception as exc:
            show_error(exc)
    return True


def _batch_reconciliation(service, user: dict, session: dict, records: list[dict]) -> None:
    from modules.form_dispatch import FormDispatch
    unresolved = [row for row in records if row['google_form_status'] in {'AUTO_UNCERTAIN', 'SUBMISSION_FAILED', 'AUTO_SUBMITTING'}]
    if unresolved:
        with st.expander("Rekonsiliasi Pengiriman", expanded=session.get('workflow_stage') == 'RECONCILIATION'):
            ids = [row['id'] for row in unresolved]
            selected = st.selectbox("Hardfile yang Diperiksa", ids, format_func=lambda value: f"Berkas sementara {next(row['provisional_file_number'] for row in unresolved if row['id'] == value)}", key=f"batch_reconcile_record:{session['id']}")
            dispatcher = FormDispatch(service)
            job = dispatcher.latest(selected, user['id'])
            if job and job['status'] in {'UNCERTAIN', 'NOT_SENT', 'SUBMITTED'}:
                st.warning("Jangan kirim ulang sebelum status record ini dipastikan. Nomor sementara dan data tetap dibekukan.")
                outcome = st.selectbox("Hasil Pemeriksaan Pengiriman", ['Pilih hasil', 'Sudah berhasil terkirim', 'Dipastikan belum terkirim'], key=f"batch_outcome:{session['id']}:{selected}")
                reason = st.text_input("Dasar Pemeriksaan", key=f"batch_reason:{session['id']}:{selected}", max_chars=400)
                checked = st.checkbox("Saya sudah memeriksa status dan bertanggung jawab atas konfirmasi ini", key=f"batch_ack:{session['id']}:{selected}")
                if st.button("Simpan Hasil Rekonsiliasi", disabled=not checked or outcome == 'Pilih hasil' or len(reason.strip()) < 8, key=f"batch_reconcile:{selected}"):
                    try:
                        dispatcher.reconcile(selected, user['id'], 'CONFIRMED' if outcome == 'Sudah berhasil terkirim' else 'NOT_SENT', reason)
                        flash("Hasil pemeriksaan tersimpan. Record yang dipastikan belum terkirim dapat diproses melalui tombol retry batch.")
                    except Exception as exc:
                        show_error(exc)
            else:
                st.info("Sistem sedang menyelesaikan upaya pengiriman. Tunggu statusnya sebelum merekonsiliasi.")
    if session.get('workflow_stage') == 'RECONCILIATION':
        eligible = any(row["google_form_status"] in {"BATCH_READY", "SUBMISSION_FAILED"} for row in records)
        if st.button("Proses Record yang Dipastikan Belum Terkirim", disabled=not eligible, key=f"retry_batch:{session['id']}"):
            try:
                FormDispatch(service).retry_box(session['id'], user['id'])
                flash("Record yang memenuhi syarat masuk antrean. Submission yang belum pasti tidak dikirim ulang.")
            except Exception as exc:
                show_error(exc)


@st.fragment(run_every="2s")
def render_box_batch(service, user: dict, session_id: int) -> None:
    from modules.auth_manager import validate_session_token
    from modules.form_dispatch import FormDispatch, configured_transport
    fresh = validate_session_token(st.session_state.get('session_token', ''))
    if not fresh or fresh['id'] != user['id'] or fresh.get('must_change_password'):
        st.warning("Sesi login berakhir. Silakan login kembali.")
        return
    try:
        session, records = service.box_batch_status(session_id, user['id'])
        render_progress(session, records)
        if _restore_review(service, user, session):
            return
        stage = session.get('workflow_stage')
        active = [row for row in records if row['google_form_status'] != 'DISCARDED']
        st.dataframe([{'Urutan': row['queue_order'], 'Nama Perusahaan': row.get('uraian_informasi'),
                       'Alamat': row.get('alamat'), 'Tahun': row.get('tahun'), 'Kondisi': row.get('tingkat_perkembangan'),
                       'Nomor Sementara': row.get('provisional_file_number'), 'Nomor Final': row.get('nomor_berkas'),
                       'Status': STATUS_LABELS.get(row['google_form_status'], row['google_form_status'])} for row in active], hide_index=True, use_container_width=True)
        if stage == 'FINALIZED':
            st.info("Data dan urutan boks sudah dibekukan. Satu batch mengirim satu respons Google Form untuk setiap hardfile, sesuai urutan.")
            transport = configured_transport()
            if not transport:
                st.warning("Pengiriman otomatis belum tersedia. Data tetap tersimpan; hubungi administrator untuk menyiapkan browser dan koneksi.")
            if st.button("Kirim Boks ke Google Form", disabled=not transport, type="primary", key=f"send_box:{session_id}"):
                FormDispatch(service).enqueue_box(session_id, user['id'])
                flash("Batch boks masuk antrean pengiriman. Tidak perlu membuka form untuk setiap hardfile.")
            with st.expander("Batalkan Finalisasi untuk Menambah atau Memperbaiki Hardfile"):
                reason = st.text_input("Alasan Pembatalan Finalisasi", max_chars=500, key=f"unfreeze_reason:{session_id}")
                if st.button("Buka Kembali Pendataan Boks", disabled=len(reason.strip()) < 8, key=f"unfreeze:{session_id}"):
                    service.unfinalize_box(session_id, user['id'], reason)
                    flash("Finalisasi dibatalkan. Tambahkan atau perbaiki hardfile, lalu validasi dan finalisasi kembali.")
        elif stage in {'SUBMITTING', 'RECONCILIATION'}:
            st.info("Pengiriman boks berlangsung di latar belakang. Nomor berkas resmi dan rekap difinalisasi setelah semua pengiriman terkonfirmasi.")
            _batch_reconciliation(service, user, session, records)
        elif stage == 'FINALIZING':
            if session.get('recap_status') == 'FAILED':
                st.warning(session.get('recap_failure') or "Rekap/folder belum selesai. Data yang telah dikirim tetap tersimpan.")
                if st.button("Coba Lagi Rekap Boks", key=f"retry_recap:{session_id}"):
                    service.retry_box_outputs(session_id, user['id'])
                    flash("Pemulihan folder dan rekap masuk antrean lokal. Google Form tidak dikirim ulang.")
            else:
                st.info("Semua pengiriman terkonfirmasi. Sistem sedang menyiapkan folder final dan rekap Excel.")
        elif stage == 'READY_TO_CLOSE':
            st.success("Seluruh submission terkonfirmasi. Nomor berkas final dan rekap Excel sudah siap.")
            path = Path(session.get('recap_path') or '')
            from modules.storage_manager import STORAGE_ROOT
            recap_ready = path.is_file() and Path(STORAGE_ROOT).resolve() in path.resolve().parents and service._good_recap(path)
            if recap_ready:
                st.download_button("Unduh Rekap Boks", path.read_bytes(), file_name=path.name, key=f"batch_download:{session_id}")
            else:
                st.warning("Rekap Excel hilang atau belum dapat dibaca. Siapkan ulang rekap tanpa mengirim Google Form lagi.")
                if st.button("Coba Lagi Rekap Boks", key=f"retry_recap:{session_id}"):
                    service.retry_box_outputs(session_id, user["id"])
                    flash("Pemulihan rekap masuk antrean lokal. Google Form tidak dikirim ulang.")
            if st.button("Tutup Sesi Boks", disabled=not recap_ready, type="primary", key=f"close_batch:{session_id}"):
                service.close_box_batch(session_id, user['id'])
                st.session_state.pop('selected_record', None)
                flash("Boks selesai. Anda dapat memulai sesi boks berikutnya.")
        elif stage == 'CLOSED':
            st.rerun(scope='app')
    except Exception as exc:
        show_error(exc)


def render_queue(service, user: dict, session: dict, records: list[dict]) -> dict | None:
    pending = [row for row in records if row["google_form_status"] not in {CONFIRMED, "DISCARDED"}]
    if session.get('submission_mode') == 'BOX_BATCH':
        key = f"queue_filter:{session['id']}"
        if st.session_state.pop(f"return_to_validation:{session['id']}", False):
            st.session_state[key] = 'Perlu Validasi'
        mode = st.radio("Tampilkan Hardfile", ['Perlu Validasi', 'Semua Hardfile untuk Review'], key=key, horizontal=True)
        if mode == 'Perlu Validasi':
            pending = [row for row in pending if row.get('verification_status') != 'TERVERIFIKASI']
    if not pending:
        st.info("Tidak ada hardfile yang menunggu validasi. Tambahkan hardfile berikutnya atau finalisasi data boks setelah seluruh hardfile fisik selesai didata.")
        return None
    ids = [row["id"] for row in pending]
    selected = st.session_state.get("selected_record")
    if selected not in ids:
        selected = ids[0]
        st.session_state["selected_record"] = selected
    labels = {row["id"]: f"Antrean {index + 1} · {row.get('uraian_informasi') or 'Hardfile belum dibaca'} · {STATUS_LABELS.get(row['google_form_status'], row['google_form_status'])}"
              for index, row in enumerate(pending)}
    widget_key = f"queue_selection:{session['id']}"
    if st.session_state.get(widget_key) not in ids:
        st.session_state.pop(widget_key, None)
    selected = st.selectbox("Hardfile dalam Antrean", ids, index=ids.index(selected), key=widget_key, format_func=labels.get)
    st.session_state["selected_record"] = selected
    for key in list(st.session_state):
        if str(key).endswith((":pages", ":preview")) and not str(key).startswith(f"record:{selected}:"):
            del st.session_state[key]
    if len(pending) > 1 and len(pending) == sum(row["google_form_status"] not in {CONFIRMED, "DISCARDED"} for row in records):
        with st.expander("Urutkan Antrean Sebelum Pengiriman"):
            position = st.number_input("Pindahkan hardfile terpilih ke urutan", min_value=1, max_value=len(pending), step=1,
                                       key=f"order:{selected}")
            if st.button("Simpan Urutan Antrean"):
                try:
                    ordered = [record_id for record_id in ids if record_id != selected]
                    ordered.insert(int(position) - 1, selected)
                    service.reorder_queue(session["id"], user["id"], ordered)
                    flash("Urutan antrean diperbarui.")
                except Exception as exc:
                    show_error(exc)
    return next(row for row in pending if row["id"] == selected)


def render_scanner(service, user: dict) -> None:
    st.title("Scan Arsip")
    session = select_session(service, user)
    if not session:
        return
    if session.get('submission_mode') == 'BOX_BATCH' and session.get('workflow_stage') != 'COLLECTING':
        render_box_batch(service, user, session['id'])
        return
    records = service.records(session["id"], user["id"])
    if _restore_review(service, user, session):
        return
    render_progress(session, records)
    render_controls(service, user, session, records)
    if session["status"] != "ACTIVE":
        return
    render_upload(service, user, session)
    record = render_queue(service, user, session, records)
    if not record:
        old=st.session_state.get('selected_record')
        if old is not None:
            clear_record_widgets(st.session_state,old)
            st.session_state['selected_record']=None
        return
    hints = service.duplicate_hints(record['id'], user['id'])
    if hints['exact_files']:
        st.warning("Isi file sama dengan arsip lain yang tersimpan, termasuk boks lain. Periksa kemungkinan duplikat sebelum mengirim.")
        if record['google_form_status'] not in LOCKED | {CONFIRMED}:
            with st.expander("Catat Pemeriksaan Duplikat"):
                reason = st.text_input("Alasan hardfile ini tetap perlu didata", max_chars=1000, key=f"duplicate_reason:{record['id']}")
                if st.button("Simpan Alasan Pengecualian Duplikat", disabled=len(reason.strip()) < 8, key=f"duplicate_review:{record['id']}"):
                    try:
                        saved = service.review_duplicate(record['id'], user['id'], reason,
                            expected_version=record.get('row_version', 0))
                        st.session_state[f"record:{record['id']}:version"] = saved['row_version']
                        flash("Pemeriksaan duplikat tercatat. Periksa data sebelum validasi.")
                    except Exception as exc:
                        show_error(exc)
    elif hints['similar_metadata']:
        st.warning("Nama, alamat, dan tahun sama dengan arsip lain. Perusahaan yang sama dapat mempunyai beberapa dokumen; periksa hardfile sebelum melanjutkan.")
    left, right = st.columns([1.05, 1], gap="large")
    with left:
        render_document(service, user, record)
    with right:
        render_verification(service, user, session, record)
