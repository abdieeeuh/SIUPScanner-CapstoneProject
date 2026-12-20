"""Recoverable numbered recaps; synthetic originals and disposable SQL only."""

from __future__ import annotations

import io
import os
from pathlib import Path
from unittest.mock import patch
import uuid

import pytest
from openpyxl import Workbook, load_workbook
from PIL import Image

from modules.archive_numbering import WorkflowError
from modules.archive_session_manager import ArchiveService
from modules.box_batch_manager import BoxBatchMixin
from modules.excel_handler import COLUMNS


@pytest.mark.parametrize("kind", ["missing", "corrupt", "wrong_headers", "valid"])
def test_recap_validation_detects_missing_corrupt_or_wrong_workbook(tmp_path, kind):
    path = tmp_path / "recap.xlsx"
    if kind == "corrupt":
        path.write_bytes(b"not an Excel document")
    elif kind in ("wrong_headers", "valid"):
        book = Workbook()
        book.active.append(COLUMNS if kind == "valid" else ["Wrong workbook"])
        book.active.append(["Petugas Sintetis", "PT Uji", "Jl. Uji 1", "2015", "BAIK", 1, "00125", 1, "folder"])
        book.save(path)
        book.close()
    assert BoxBatchMixin._good_recap(path) is (kind == "valid")


MYSQL = pytest.mark.skipif(os.getenv("ARSIP_MYSQL_TEST") != "1", reason="Dedicated disposable MySQL required")


@pytest.fixture
def numbered_box(tmp_path, monkeypatch):
    from modules import db_manager as db
    from modules import storage_manager as storage

    assert db.MYSQL_DATABASE == "arsip_test" and db.MYSQL_PORT == 13306
    root = tmp_path / "originals"
    monkeypatch.setattr(storage, "STORAGE_ROOT", root)
    users = []
    service = ArchiveService()

    def make(*, historical=False):
        with db.get_connection() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users(username,full_name,password_hash,google_form_officer) VALUES(%s,'Petugas Output','unused','Petugas Output')",
                ("output_" + uuid.uuid4().hex[:12],),
            )
            user_id = cur.lastrowid
            users.append(user_id)
            box = str(int(uuid.uuid4().hex[:12], 16))
            legacy_path = root / "historical-originals" / (box + ".png")
            if historical:
                legacy_path.parent.mkdir(parents=True, exist_ok=True)
                legacy_path.write_bytes(b"immutable historical original")
                cur.execute(
                    "INSERT INTO arsip_siup(user_id,petugas,uraian_informasi,alamat,tahun,nomor_boks,nomor_berkas,folder_arsip,google_form_status,verification_status) VALUES(%s,'Petugas Lama','PT HISTORIS','Jl. Lama','2014',%s,1,%s,'SUBMISSION_CONFIRMED','TERVERIFIKASI')",
                    (user_id, box, str(legacy_path.parent)),
                )
            conn.commit()
        session = service.start_session(user_id, box, "2015", reconciled_next=2 if historical else None)
        buffer = io.BytesIO()
        Image.new("RGB", (80, 120), "white").save(buffer, format="PNG")
        records = []
        for index in range(2):
            draft = str(uuid.uuid4())
            saved = storage.save_draft_documents(
                session["id"], draft, [("scan.png", buffer.getvalue())], root=root
            )
            row = service.create_draft(session["id"], user_id, draft, saved["folder"], saved["document_hash"])
            if service.duplicate_hints(row['id'], user_id)['exact_files']:
                service.review_duplicate(row['id'], user_id, 'Fixture original identik untuk uji fencing output',
                                          expected_version=row['row_version'])
            records.append(
                service.verify_record(row["id"], user_id, f"PT BARU {index}", "Jl. Uji", "2015", "BAIK")
            )
        service.finalize_box_data(session["id"], user_id, True)
        # The output tests start after accepted officer confirmations. No network
        # or global form-job fixture is needed to exercise local output recovery.
        with service._transaction() as cur:
            cur.execute(
                "UPDATE archive_sessions SET workflow_stage='SUBMITTING' WHERE id=%s", (session["id"],)
            )
            owner = service._user(cur, user_id)
            frozen = service._session(cur, session["id"], owner)
            for record in records:
                row = service._fetch_record(cur, record["id"], lock=True)
                service._batch_receipt(cur, frozen, row, "OFFICER_CONFIRMED", None, user_id)
        assert service.session(session["id"], user_id)["workflow_stage"] == "FINALIZING"
        return service, session, records, user_id, legacy_path

    with patch("modules.google_form_handler.officer_choices", return_value=("Petugas Output",)):
        try:
            yield make
        finally:
            with db.get_connection() as conn, conn.cursor() as cur:
                for user_id in users:
                    cur.execute("DELETE FROM arsip_siup WHERE user_id=%s", (user_id,))
                    cur.execute("DELETE FROM audit_logs WHERE user_id=%s", (user_id,))
                    cur.execute("DELETE FROM archive_sessions WHERE assigned_user_id=%s", (user_id,))
                    cur.execute("DELETE FROM users WHERE id=%s", (user_id,))
                conn.commit()


@MYSQL
def test_box_recap_keeps_final_historical_records_from_another_session(numbered_box):
    service, session, records, user_id, legacy_path = numbered_box(historical=True)
    historical_original = legacy_path.read_bytes()
    done = service.finish_box_outputs(session["id"])
    assert done["workflow_stage"] == "READY_TO_CLOSE"
    book = load_workbook(done["recap_path"], read_only=True)
    try:
        rows = list(book.active.values)
    finally:
        book.close()
    assert list(rows[0]) == COLUMNS
    assert {row[1] for row in rows[1:]} == {"PT HISTORIS", "PT BARU 0", "PT BARU 1"}
    assert sorted(row[7] for row in rows[1:]) == [1, 2, 3]
    assert legacy_path.read_bytes() == historical_original
    current = service.records(session["id"], user_id)
    assert [row["nomor_berkas"] for row in current] == [2, 3]
    assert all("BERKAS-" in row["folder_arsip"] for row in current)


@MYSQL
@pytest.mark.parametrize("kind", ["missing", "corrupt"])
def test_ready_box_can_rebuild_lost_recap_without_changing_confirmed_numbers(numbered_box, kind):
    service, session, records, user_id, _ = numbered_box()
    done = service.finish_box_outputs(session["id"])
    path = Path(done["recap_path"])
    if kind == "missing":
        path.unlink()
    else:
        path.write_bytes(b"corrupted recap")
    with pytest.raises(WorkflowError):
        service.close_box_batch(session["id"], user_id)
    pending = service.retry_box_outputs(session["id"], user_id)
    assert pending["workflow_stage"] == "FINALIZING" and pending["recap_status"] == "PENDING"
    rebuilt = service.finish_box_outputs(session["id"])
    assert rebuilt["recap_status"] == "READY" and BoxBatchMixin._good_recap(Path(rebuilt["recap_path"]))
    assert [row["nomor_berkas"] for row in service.records(session["id"], user_id)] == [1, 2]
    assert all(
        row["google_form_status"] == "SUBMISSION_CONFIRMED" for row in service.records(session["id"], user_id)
    )
    assert service.close_box_batch(session["id"], user_id)["status"] == "COMPLETED"


@MYSQL
def test_expired_output_worker_cannot_replace_a_newer_ready_recap(numbered_box):
    from modules import db_manager as db

    service, session, _, user_id, _ = numbered_box()
    original_write = service._write_box_outputs
    protected = {}

    def newer_worker_finishes_after_old_worker_builds(frozen, rows, token):
        staged, destination = original_write(frozen, rows, token)
        # Simulate the first worker being suspended beyond its lease; another
        # real worker acquires the expired lease and commits the canonical recap.
        with db.get_connection() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE archive_sessions SET recap_lease_expires_at=DATE_SUB(NOW(),INTERVAL 1 SECOND) WHERE id=%s",
                (session["id"],),
            )
            conn.commit()
        newer = ArchiveService()
        result = newer.finish_box_outputs(session["id"])
        assert result["workflow_stage"] == "READY_TO_CLOSE"
        book = load_workbook(destination)
        book.properties.creator = "Newer output worker"
        book.save(destination)
        book.close()
        protected["path"] = destination
        protected["bytes"] = Path(destination).read_bytes()
        return staged, destination

    with patch.object(
        service, "_write_box_outputs", side_effect=newer_worker_finishes_after_old_worker_builds
    ):
        try:
            service.finish_box_outputs(session["id"])
        except WorkflowError:
            pass  # A stale lease may be reported explicitly, but must not write.
    assert protected["path"].read_bytes() == protected["bytes"]
    fresh = service.session(session["id"], user_id)
    assert fresh["workflow_stage"] == "READY_TO_CLOSE" and fresh["recap_status"] == "READY"
