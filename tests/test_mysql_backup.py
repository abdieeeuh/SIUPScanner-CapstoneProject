"""Real SQL + original-file recovery in dedicated disposable *_test databases."""

import json
import os
from pathlib import Path
import uuid
from unittest.mock import patch
import pytest
from modules import db_manager as db
from modules.archive_session_manager import ArchiveService
from modules.backup_manager import build_full_backup_zip, restore_from_backup_zip
from modules.storage_manager import save_draft_documents, finalize_draft_documents
from migrations.migrate import migrate

pytestmark = pytest.mark.skipif(
    os.getenv("ARSIP_BACKUP_TEST") != "1", reason="Dedicated backup integration DBs not enabled"
)


def clear_own_database(name):
    assert name in ("arsip_backup_test", "arsip_restore_test")
    with patch.object(db, "MYSQL_DATABASE", name), db.get_connection() as conn, conn.cursor() as cur:
        for table in (
            "peminjaman_arsip",
            "audit_logs",
            "arsip_siup",
            "archive_sessions",
            "user_sessions",
            "auth_login_attempts",
            "users",
        ):
            cur.execute(f"DELETE FROM `{table}`")
        conn.commit()


def test_real_migration_and_backup_roundtrip(tmp_path, monkeypatch):
    # These two empty databases must be provisioned specifically for this opt-in suite.
    assert db.MYSQL_PORT != 3306
    for name in ("arsip_backup_test", "arsip_restore_test"):
        with patch.object(db, "MYSQL_DATABASE", name):
            migrate(tmp_path / ("schema_" + name))
    clear_own_database("arsip_backup_test")
    clear_own_database("arsip_restore_test")
    monkeypatch.setenv("ARSIP_MAINTENANCE", "true")
    source = tmp_path / "source"
    destination = tmp_path / "restored"
    try:
        with patch.object(db, "MYSQL_DATABASE", "arsip_backup_test"):
            with db.get_connection() as conn, conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users(username,full_name,password_hash,role,google_form_officer) VALUES('backup_admin','Petugas Uji','hash','admin','Petugas Uji')"
                )
                uid = cur.lastrowid
                conn.commit()
            service = ArchiveService(submission_validator=lambda row: None, session_validator=lambda user, box: None, document_validator=lambda row: None)
            session = service.start_session(uid, "00125", "2015")
            # Preserve the old per-record recovery contract for an existing session.
            with db.get_connection() as conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE archive_sessions SET submission_mode='PER_RECORD' WHERE id=%s", (session["id"],)
                )
                conn.commit()
            originals = []
            for index in range(2):
                did = str(uuid.uuid4())
                info = save_draft_documents(
                    str(session["id"]),
                    did,
                    [("original.png", b"original-exact-" + bytes([index]))],
                    root=source,
                )
                row = service.create_draft(session["id"], uid, did, info["folder"], info["document_hash"], auto_process=True)
                if index == 0:
                    service.verify_record(row["id"], uid, "PT TEST", "Jl. Test No. 1", "2015", "BAIK")
                    service.prepare_submission(row["id"], uid)
                    service.mark_form_opened(row["id"], uid)
                    service.confirm_submission(row["id"], uid)
                    final = finalize_draft_documents(str(session["id"]), did, "00125", 1, root=source)
                    with db.get_connection() as conn, conn.cursor() as cur:
                        cur.execute(
                            "UPDATE arsip_siup SET folder_arsip=%s WHERE id=%s", (str(final), row["id"])
                        )
                        conn.commit()
                originals.append(did)
            backup_path = migrate(tmp_path / "migration_backup")
            snapshot = json.loads(backup_path.read_text())
            assert len(snapshot["tables"]["arsip_siup"]) == 2
            assert (backup_path.stat().st_mode & 0o777) == 0o600
            assert service.session(session["id"], uid)["next_file_number"] == 2
            raw = build_full_backup_zip(tmp_path / "no.xlsx", tmp_path / "no.csv", source, admin_user_id=uid)
        with patch.object(db, "MYSQL_DATABASE", "arsip_restore_test"):
            migrate(tmp_path / "restore_schema_backup")
            ok, msg = restore_from_backup_zip(
                raw, tmp_path / "restored.xlsx", tmp_path / "restored.csv", destination
            )
            assert ok, msg
            service = ArchiveService(submission_validator=lambda row: None, session_validator=lambda user, box: None, document_validator=lambda row: None)
            rows = service.records(session["id"], uid)
            assert [r["google_form_status"] for r in rows] == ["SUBMISSION_CONFIRMED", "DRAFT"]
            assert service.session(session["id"], uid)["next_file_number"] == 2
            assert service.session(session["id"], uid)["restore_review_required"] == 1
            from modules.processing_queue import ProcessingQueue
            assert ProcessingQueue().claim('restore-review-barrier') is None
            with db.get_connection() as conn, conn.cursor() as cur:
                cur.execute('SELECT status FROM processing_requests WHERE record_id=%s', (rows[1]['id'],))
                assert cur.fetchone()['status'] == 'WAITING'
            for row in rows:
                folder = Path(row["folder_arsip"])
                assert destination.resolve() in folder.parents
                assert (folder / "original_01.png").read_bytes().startswith(b"original-exact-")
                assert (folder / "original_01.png").stat().st_mode & 0o777 == 0o600
            # Repeated restore refuses existing database/storage, without changing rows.
            assert not restore_from_backup_zip(raw, tmp_path / "r.xlsx", tmp_path / "r.csv", destination)[0]
            assert len(service.records(session["id"], uid)) == 2
    finally:
        clear_own_database("arsip_backup_test")
        clear_own_database("arsip_restore_test")


def initialize_batch_backup_databases(tmp_path):
    assert db.MYSQL_PORT != 3306
    for name in ("arsip_backup_test", "arsip_restore_test"):
        with patch.object(db, "MYSQL_DATABASE", name):
            migrate(tmp_path / ("schema_" + name))
        clear_own_database(name)


def create_synthetic_batch(count, source):
    import io
    from PIL import Image
    from modules.form_dispatch import FormDispatch

    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users(username,full_name,password_hash,role,google_form_officer) VALUES('batch_backup_admin','Petugas Uji','hash','admin','Petugas Uji')"
        )
        uid = cur.lastrowid
        conn.commit()
    service = ArchiveService(submission_validator=lambda row: None, session_validator=lambda user, box: None, document_validator=lambda row: None)
    session = service.start_session(uid, "00226", "2015")
    image = Image.new("RGB", (80, 100), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    rows = []
    for index in range(count):
        image.putpixel((0, 0), (index, 0, 0))
        buffer = io.BytesIO()
        image.save(buffer, format='PNG')
        did = str(uuid.uuid4())
        saved = save_draft_documents(session["id"], did, [("page.png", buffer.getvalue())], root=source)
        row = service.create_draft(session["id"], uid, did, saved["folder"], saved["document_hash"])
        rows.append(
            service.verify_record(
                row["id"], uid, f"PT SYNTHETIC {index}", "Jl. Synthetic No. 1", "2015", "BAIK"
            )
        )
    service.finalize_box_data(session["id"], uid, True)
    dispatch = FormDispatch(service, transport="browser")
    dispatch.enqueue_box(session["id"], uid)
    return service, session, rows, uid, dispatch


def accept_fixture_job(dispatch, job):
    from types import SimpleNamespace

    dispatch._record_result(
        job["id"],
        SimpleNamespace(
            status="SUBMITTED",
            idempotency_key=job["id"],
            payload_hash=job["payload_hash"],
            attempted=True,
            remote_response_id=None,
        ),
    )
    return dispatch.finalize(job["id"])


def test_restored_partial_batch_quarantines_unsent_jobs_and_never_auto_sends(tmp_path, monkeypatch):
    from modules.form_dispatch import FormDispatch

    initialize_batch_backup_databases(tmp_path)
    monkeypatch.setenv("ARSIP_MAINTENANCE", "true")
    source = tmp_path / "source"
    destination = tmp_path / "restored"
    try:
        with patch("modules.google_form_handler.officer_choices", return_value=("Petugas Uji",)):
            with patch.object(db, "MYSQL_DATABASE", "arsip_backup_test"):
                service, session, rows, uid, dispatch = create_synthetic_batch(2, source)
                job = dispatch.claim()
                accept_fixture_job(dispatch, job)
                assert all(row["nomor_berkas"] is None for row in service.records(session["id"], uid))
                raw = build_full_backup_zip(
                    tmp_path / "none.xlsx", tmp_path / "none.csv", source, admin_user_id=uid
                )
            with patch.object(db, "MYSQL_DATABASE", "arsip_restore_test"):
                ok, message = restore_from_backup_zip(
                    raw, tmp_path / "out.xlsx", tmp_path / "out.csv", destination
                )
                assert ok, message
                service = ArchiveService(submission_validator=lambda row: None, session_validator=lambda user, box: None, document_validator=lambda row: None)
                restored = service.records(session["id"], uid)
                assert [row["google_form_status"] for row in restored] == [
                    "SUBMISSION_CONFIRMED",
                    "AUTO_UNCERTAIN",
                ]
                assert [row["provisional_file_number"] for row in restored] == [1, 2]
                assert all(row["nomor_berkas"] is None for row in restored)
                assert service.session(session["id"], uid)["restore_review_required"] == 1
                dispatch = FormDispatch(
                    service,
                    transport="browser",
                    client_factory=lambda _: (_ for _ in ()).throw(AssertionError("Unexpected network")),
                )
                assert dispatch.claim() is None
                assert not dispatch.run_once()
                service.acknowledge_restored_box(
                    session["id"], uid, "Petugas memeriksa catatan respons sesudah backup."
                )
                assert dispatch.claim() is None
                dispatch.reconcile(
                    rows[1]["id"], uid, "NOT_SENT", "Petugas memastikan respons kedua belum pernah diterima."
                )
                dispatch.retry_box(session["id"], uid)
                retry = dispatch.claim()
                assert retry["record"]["provisional_file_number"] == 2
                accept_fixture_job(dispatch, retry)
                assert [row["nomor_berkas"] for row in service.records(session["id"], uid)] == [1, 2]
                assert service.session(session["id"], uid)["next_file_number"] == 3
    finally:
        clear_own_database("arsip_backup_test")
        clear_own_database("arsip_restore_test")


def test_ready_batch_recap_is_rebased_and_close_requires_restore_review(tmp_path, monkeypatch):
    from modules import storage_manager as storage

    initialize_batch_backup_databases(tmp_path)
    monkeypatch.setenv("ARSIP_MAINTENANCE", "true")
    source = tmp_path / "source"
    destination = tmp_path / "restored"
    try:
        with patch("modules.google_form_handler.officer_choices", return_value=("Petugas Uji",)):
            with (
                patch.object(db, "MYSQL_DATABASE", "arsip_backup_test"),
                patch.object(storage, "STORAGE_ROOT", source),
            ):
                service, session, _, uid, dispatch = create_synthetic_batch(1, source)
                accept_fixture_job(dispatch, dispatch.claim())
                ready = service.finish_box_outputs(session["id"])
                assert ready["workflow_stage"] == "READY_TO_CLOSE"
                old_path = Path(ready["recap_path"])
                raw = build_full_backup_zip(
                    tmp_path / "none.xlsx", tmp_path / "none.csv", source, admin_user_id=uid
                )
            with patch.object(db, "MYSQL_DATABASE", "arsip_restore_test"):
                ok, message = restore_from_backup_zip(
                    raw, tmp_path / "out.xlsx", tmp_path / "out.csv", destination
                )
                assert ok, message
                service = ArchiveService(submission_validator=lambda row: None, session_validator=lambda user, box: None, document_validator=lambda row: None)
                restored = service.session(session["id"], uid)
                assert restored["workflow_stage"] == "READY_TO_CLOSE" and restored["recap_status"] == "READY"
                new_path = Path(restored["recap_path"])
                assert (
                    new_path == destination.resolve() / old_path.relative_to(source.resolve())
                    and new_path.is_file()
                )
                assert restored["recap_lease_token"] is None
                with pytest.raises(ValueError, match="pemulihan"):
                    service.close_box_batch(session["id"], uid)
                service.acknowledge_restored_box(
                    session["id"], uid, "Petugas memeriksa konfirmasi dan rekap hasil pemulihan."
                )
                assert service.close_box_batch(session["id"], uid)["status"] == "COMPLETED"
    finally:
        clear_own_database("arsip_backup_test")
        clear_own_database("arsip_restore_test")
