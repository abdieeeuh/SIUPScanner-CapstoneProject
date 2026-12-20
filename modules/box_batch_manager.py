"""Freeze verified box data, finalize numbers together, then produce local outputs.

No Google Form network requests live here. Collection, remote confirmations and
final numbered recap remain separate, recoverable database facts.
"""

from __future__ import annotations

from pathlib import Path
import os
import tempfile
import uuid
from modules.archive_numbering import WorkflowError

CONFIRMED = "SUBMISSION_CONFIRMED"


def frozen_batch_members(session: dict, records: list[dict]) -> list[dict]:
    start, count = session.get("batch_initial_file_number"), session.get("batch_record_count")
    if (
        session.get("submission_mode") != "BOX_BATCH"
        or not session.get("batch_id")
        or type(start) is not int
        or start < 1
        or type(count) is not int
        or count < 1
    ):
        raise WorkflowError("Manifest finalisasi boks belum valid.")
    active = [row for row in records if row.get("google_form_status") != "DISCARDED"]
    members = [
        row
        for row in active
        if row.get("provisional_file_number") is not None
        and start <= row["provisional_file_number"] < start + count
    ]
    ordered = sorted(members, key=lambda row: row["provisional_file_number"])
    if [row["provisional_file_number"] for row in ordered] != list(range(start, start + count)):
        raise WorkflowError("Nomor sementara boks tidak lengkap atau bertabrakan. Jangan mengirim ulang.")
    member_ids = {row["id"] for row in ordered}
    if any(
        row["id"] not in member_ids
        and not (
            row.get("google_form_status") == CONFIRMED
            and row.get("nomor_berkas") is not None
            and row["nomor_berkas"] < start
        )
        for row in active
    ):
        raise WorkflowError("Isi boks berbeda dari data yang telah dibekukan.")
    return ordered


class BoxBatchMixin:
    @staticmethod
    def _batch_rows(cur, session_id):
        cur.execute(
            "SELECT * FROM arsip_siup WHERE archive_session_id=%s ORDER BY queue_order,id FOR UPDATE",
            (session_id,),
        )
        return list(cur.fetchall())

    def finalize_box_data(self, session_id, user_id, physical_complete=False):
        if physical_complete is not True:
            raise WorkflowError("Konfirmasikan seluruh hardfile fisik sudah didata sebelum finalisasi boks.")
        with self._transaction() as cur:
            user = self._user(cur, user_id)
            session = self._session(cur, session_id, user)
            if session.get("submission_mode") != "BOX_BATCH":
                raise WorkflowError("Alihkan sesi lama ke alur batch setelah submission lama diselesaikan.")
            if session.get("workflow_stage") != "COLLECTING":
                frozen_batch_members(session, self._batch_rows(cur, session_id))
                return session
            self._active(session)
            rows = self._batch_rows(cur, session_id)
            pending = [r for r in rows if r["google_form_status"] not in (CONFIRMED, "DISCARDED")]
            if not pending or any(
                r["verification_status"] != "TERVERIFIKASI" or r["google_form_status"] != "VERIFIED"
                for r in pending
            ):
                raise WorkflowError(
                    "Semua hardfile harus tervalidasi. Selesaikan draft dan koreksi sebelum finalisasi."
                )
            cur.execute(
                "SELECT j.id FROM processing_jobs j JOIN arsip_siup r ON r.id=j.record_id WHERE r.archive_session_id=%s AND j.status IN ('QUEUED','RUNNING') LIMIT 1",
                (session_id,),
            )
            if cur.fetchone():
                raise WorkflowError("Tunggu atau batalkan pekerjaan pembacaan sebelum finalisasi boks.")
            cur.execute(
                "SELECT j.id FROM form_submission_jobs j JOIN arsip_siup r ON r.id=j.record_id WHERE r.archive_session_id=%s AND r.google_form_status<>%s AND j.status IN ('QUEUED','RUNNING','UNCERTAIN','SUBMITTED') LIMIT 1",
                (session_id, CONFIRMED),
            )
            if cur.fetchone():
                raise WorkflowError("Rekonsiliasi submission sebelumnya sebelum membekukan data boks.")
            for offset, row in enumerate(pending):
                number = session["next_file_number"] + offset
                self._check_submission(cur, {**row, "provisional_file_number": number}, user)
                self._update(
                    cur, row["id"], {"provisional_file_number": number, "google_form_status": "BATCH_READY"}
                )
            cur.execute(
                "UPDATE archive_sessions SET workflow_stage='FINALIZED',batch_id=%s,batch_initial_file_number=next_file_number,batch_record_count=%s,data_finalized_at=NOW(),data_finalized_by=%s,updated_at=NOW() WHERE id=%s",
                (str(uuid.uuid4()), len(pending), user_id, session_id),
            )
            self._audit(cur, user, "BOX_DATA_FINALIZED", str(session_id), f"records:{len(pending)}")
            return self._session(cur, session_id, user, lock=False)

    def _batch_receipt(self, cur, session, row, method, remote_response_id, confirmed_by):
        rows = self._batch_rows(cur, session["id"])
        members = frozen_batch_members(session, rows)
        if row["id"] not in {item["id"] for item in members}:
            raise WorkflowError("Record bukan anggota batch final.")
        if session["workflow_stage"] not in (
            "SUBMITTING",
            "RECONCILIATION",
            "FINALIZING",
            "READY_TO_CLOSE",
            "CLOSED",
        ):
            raise WorkflowError("Batch belum dimulai; receipt perlu diperiksa administrator.")
        if row["google_form_status"] != CONFIRMED:
            self._update(
                cur,
                row["id"],
                {
                    "google_form_status": CONFIRMED,
                    "confirmation_method": method,
                    "remote_response_id": remote_response_id,
                    "submission_confirmed_by": confirmed_by,
                    "failure_reason": None,
                },
            )
            cur.execute("UPDATE arsip_siup SET submission_confirmed_at=NOW() WHERE id=%s", (row["id"],))
            cur.execute("SELECT id,username FROM users WHERE id=%s", (confirmed_by,))
            self._audit(cur, cur.fetchone(), "SUBMISSION_CONFIRMED", str(row["id"]), method)
            rows = self._batch_rows(cur, session["id"])
            members = frozen_batch_members(session, rows)
        if all(item["google_form_status"] == CONFIRMED for item in members):
            self._finalize_batch_numbers(cur, session, members)
        return self._fetch_record(cur, row["id"])

    def _finalize_batch_numbers(self, cur, session, members):
        end = session["batch_initial_file_number"] + session["batch_record_count"]
        if session["workflow_stage"] in ("FINALIZING", "READY_TO_CLOSE", "CLOSED"):
            if session["next_file_number"] != end or any(
                r["nomor_berkas"] != r["provisional_file_number"] for r in members
            ):
                raise WorkflowError("Nomor final batch berubah. Rekonsiliasi administrator diperlukan.")
            return
        if session["next_file_number"] != session["batch_initial_file_number"] or any(
            r["nomor_berkas"] is not None for r in members
        ):
            raise WorkflowError("Urutan resmi batch tidak konsisten. Bukti pengiriman tetap tersimpan.")
        for row in members:
            self._update(cur, row["id"], {"nomor_berkas": row["provisional_file_number"]})
        cur.execute(
            "UPDATE archive_sessions SET next_file_number=%s,workflow_stage='FINALIZING',all_confirmed_at=NOW(),recap_status='PENDING',recap_failure=NULL,updated_at=NOW() WHERE id=%s",
            (end, session["id"]),
        )

    def finish_box_outputs(self, session_id):
        """Trusted worker action, fenced by a lease. Does not send Google Forms."""
        token = str(uuid.uuid4())
        with self._transaction() as cur:
            cur.execute(
                "SELECT *,recap_lease_expires_at>NOW() AS output_running FROM archive_sessions WHERE id=%s FOR UPDATE",
                (session_id,),
            )
            session = cur.fetchone()
            if not session or session["workflow_stage"] != "FINALIZING" or session.get("output_running"):
                return session
            rows = self._batch_rows(cur, session_id)
            members = frozen_batch_members(session, rows)
            if any(
                r["google_form_status"] != CONFIRMED or r["nomor_berkas"] != r["provisional_file_number"]
                for r in members
            ):
                raise WorkflowError("Konfirmasi dan nomor berkas harus lengkap sebelum rekap.")
            cur.execute(
                "UPDATE archive_sessions SET recap_status='PROCESSING',recap_lease_token=%s,recap_lease_expires_at=DATE_ADD(NOW(),INTERVAL 10 MINUTE) WHERE id=%s",
                (token, session_id),
            )
        staged = None
        try:
            staged, destination = self._write_box_outputs(session, rows, token)
            with self._transaction() as cur:
                self._require_output_lease(cur, session_id, token)
                os.replace(staged, destination)
                ready_stage = "CLOSED" if session["status"] == "COMPLETED" else "READY_TO_CLOSE"
                cur.execute(
                    "UPDATE archive_sessions SET workflow_stage=%s,recap_status='READY',recap_path=%s,recap_failure=NULL,recap_lease_token=NULL,recap_lease_expires_at=NULL,updated_at=NOW() WHERE id=%s AND recap_lease_token=%s",
                    (ready_stage, str(destination.resolve()), session_id, token),
                )
                cur.execute("SELECT * FROM archive_sessions WHERE id=%s", (session_id,))
                return cur.fetchone()
        except Exception as exc:
            with self._transaction() as cur:
                cur.execute(
                    "UPDATE archive_sessions SET recap_status='FAILED',recap_failure='Folder atau rekap gagal disiapkan. Periksa penyimpanan lalu coba lagi.',recap_lease_token=NULL,recap_lease_expires_at=NULL WHERE id=%s AND recap_lease_token=%s",
                    (session_id, token),
                )
            raise WorkflowError(
                "Pengiriman sudah terkonfirmasi. Rekap perlu dicoba ulang; jangan kirim Google Form lagi."
            ) from exc
        finally:
            if staged is not None:
                Path(staged).unlink(missing_ok=True)

    @staticmethod
    def _require_output_lease(cur, session_id, token):
        cur.execute(
            "SELECT recap_lease_token,recap_lease_expires_at>NOW() AS valid,workflow_stage FROM archive_sessions WHERE id=%s FOR UPDATE",
            (session_id,),
        )
        row = cur.fetchone()
        if (
            not row
            or row["recap_lease_token"] != token
            or not row["valid"]
            or row["workflow_stage"] != "FINALIZING"
        ):
            raise WorkflowError("Pekerjaan rekap sudah diambil proses lain. Hasil lama tidak diterapkan.")

    @staticmethod
    def _good_recap(path):
        from openpyxl import load_workbook
        from modules.excel_handler import COLUMNS

        if not path or not Path(path).is_file():
            return False
        try:
            workbook = load_workbook(path, read_only=True)
            try:
                return [cell.value for cell in next(workbook.active.rows)] == COLUMNS
            finally:
                workbook.close()
        except Exception:
            return False

    def _write_box_outputs(self, session, rows, token):
        from modules import storage_manager as storage
        from modules.excel_handler import rebuild_excel_from_records

        members = frozen_batch_members(session, rows)
        for row in members:
            if not row.get("folder_arsip"):
                continue
            with self._transaction() as cur:
                self._require_output_lease(cur, session["id"], token)
            final = storage.finalize_draft_documents(
                session["id"],
                row["draft_id"],
                session["box_number"],
                row["nomor_berkas"],
                root=storage.STORAGE_ROOT,
            )
            with self._transaction() as cur:
                self._require_output_lease(cur, session["id"], token)
                cur.execute("UPDATE arsip_siup SET folder_arsip=%s WHERE id=%s", (str(final), row["id"]))
        with self._transaction() as cur:
            self._require_output_lease(cur, session["id"], token)
            cur.execute(
                "SELECT * FROM arsip_siup WHERE nomor_boks=%s AND google_form_status='SUBMISSION_CONFIRMED' AND nomor_berkas IS NOT NULL ORDER BY nomor_berkas",
                (session["box_number"],),
            )
            recap_rows = list(cur.fetchall())
        destination = storage.boks_excel_path(session["box_number"], root=storage.STORAGE_ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, name = tempfile.mkstemp(prefix=".recap-", suffix=".xlsx", dir=destination.parent)
        os.close(descriptor)
        staged = Path(name)
        try:
            rebuild_excel_from_records(recap_rows, staged)
        except Exception:
            staged.unlink(missing_ok=True)
            raise
        return staged, destination

    def retry_box_outputs(self, session_id, user_id):
        with self._transaction() as cur:
            user = self._user(cur, user_id)
            session = self._session(cur, session_id, user, admin_read=True)
            missing_ready = session["workflow_stage"] == "READY_TO_CLOSE" and not self._good_recap(
                session.get("recap_path")
            )
            if not missing_ready and (
                session["workflow_stage"] != "FINALIZING" or session["recap_status"] != "FAILED"
            ):
                raise WorkflowError("Rekap boks belum memerlukan percobaan ulang.")
            cur.execute(
                "UPDATE archive_sessions SET workflow_stage='FINALIZING',recap_status='PENDING',recap_failure=NULL,recap_lease_token=NULL,recap_lease_expires_at=NULL WHERE id=%s",
                (session_id,),
            )
            self._audit(cur, user, "BOX_RECAP_RETRY", str(session_id))
            return self._session(cur, session_id, user, lock=False, admin_read=True)

    def close_box_batch(self, session_id, user_id, physical_complete=True):
        with self._transaction() as cur:
            user = self._user(cur, user_id)
            session = self._session(cur, session_id, user, admin_read=True)
            if session["status"] == "COMPLETED":
                return session
            if session.get("restore_review_required"):
                raise WorkflowError("Periksa hasil pemulihan sebelum menutup boks.")
            if (
                physical_complete is not True
                or session["workflow_stage"] != "READY_TO_CLOSE"
                or session["recap_status"] != "READY"
            ):
                raise WorkflowError(
                    "Tunggu seluruh konfirmasi, nomor final dan rekap sebelum menutup sesi boks."
                )
            members = frozen_batch_members(session, self._batch_rows(cur, session_id))
            if any(
                r["google_form_status"] != CONFIRMED or r["nomor_berkas"] != r["provisional_file_number"]
                for r in members
            ):
                raise WorkflowError("Masih ada hardfile yang belum selesai.")
            if not self._good_recap(session.get("recap_path")):
                raise WorkflowError("Rekap tidak ditemukan. Pulihkan rekap sebelum menutup boks.")
            cur.execute(
                "UPDATE archive_sessions SET status='COMPLETED',workflow_stage='CLOSED',completed_at=NOW(),updated_at=NOW() WHERE id=%s",
                (session_id,),
            )
            self._audit(cur, user, "BOX_COMPLETED", str(session_id))
            return self._counts(cur, self._session(cur, session_id, user, lock=False, admin_read=True))

    def convert_to_box_batch(self, session_id, user_id):
        with self._transaction() as cur:
            user = self._user(cur, user_id)
            session = self._session(cur, session_id, user)
            self._active(session)
            rows = self._batch_rows(cur, session_id)
            if session.get("submission_mode") == "BOX_BATCH":
                return session
            if rows and all(r["google_form_status"] in (CONFIRMED, "DISCARDED") for r in rows):
                raise WorkflowError(
                    "Sesi lama sudah selesai didata. Tutup sesi lama atau tambahkan hardfile yang masih tersisa sebelum beralih ke batch."
                )
            if any(
                r["google_form_status"] not in ("DRAFT", "EXTRACTED", "VERIFIED", CONFIRMED, "DISCARDED")
                or (r["provisional_file_number"] is not None and r["google_form_status"] != CONFIRMED)
                for r in rows
            ):
                raise WorkflowError("Rekonsiliasi seluruh submission lama sebelum beralih ke batch boks.")
            cur.execute(
                "SELECT j.id FROM form_submission_jobs j JOIN arsip_siup r ON r.id=j.record_id WHERE r.archive_session_id=%s AND r.google_form_status<>%s AND j.status IN ('QUEUED','RUNNING','UNCERTAIN','SUBMITTED') LIMIT 1",
                (session_id, CONFIRMED),
            )
            if cur.fetchone():
                raise WorkflowError("Antrean lama belum selesai direkonsiliasi.")
            cur.execute(
                "UPDATE archive_sessions SET submission_mode='BOX_BATCH',workflow_stage='COLLECTING' WHERE id=%s",
                (session_id,),
            )
            self._audit(cur, user, "BOX_BATCH_ENABLED", str(session_id))
            return self._session(cur, session_id, user, lock=False)

    def acknowledge_restored_box(self, session_id, user_id, reason):
        if len(str(reason).strip()) < 8:
            raise WorkflowError("Catat dasar pemeriksaan status sesudah pemulihan backup.")
        with self._transaction() as cur:
            user = self._user(cur, user_id)
            self._session(cur, session_id, user, admin_read=True)
            cur.execute("UPDATE archive_sessions SET restore_review_required=0 WHERE id=%s", (session_id,))
            self._audit(cur, user, "RESTORE_REVIEWED", str(session_id), str(reason)[:400])
            return self._session(cur, session_id, user, lock=False, admin_read=True)

    def box_batch_status(self, session_id, user_id):
        """Polling payload deliberately excludes OCR, images and AI raw results."""
        with self._transaction() as cur:
            user = self._user(cur, user_id)
            session = self._session(cur, session_id, user, lock=False, admin_read=True)
            cur.execute(
                "SELECT id,archive_session_id,queue_order,petugas,uraian_informasi,alamat,tahun,"
                "tingkat_perkembangan,jumlah,nomor_boks,nomor_berkas,provisional_file_number,"
                "verification_status,google_form_status,confirmation_method,submission_confirmed_at,failure_reason "
                "FROM arsip_siup WHERE archive_session_id=%s ORDER BY queue_order,id",
                (session_id,),
            )
            rows = list(cur.fetchall())
            return session, rows
