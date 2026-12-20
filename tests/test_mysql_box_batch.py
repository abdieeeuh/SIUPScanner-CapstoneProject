"""New box acceptance scenario on disposable MySQL; zero Google requests."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import uuid
import pytest
from modules import db_manager as db
from modules.archive_session_manager import ArchiveService
from modules.form_dispatch import FormDispatch
from modules.processing_queue import ProcessingQueue

pytestmark = pytest.mark.skipif(
    os.getenv("ARSIP_MYSQL_TEST") != "1", reason="Dedicated test database required"
)


@pytest.fixture
def box(tmp_path):
    assert db.MYSQL_DATABASE == "arsip_test" and db.MYSQL_PORT == 13306
    with db.get_connection() as c, c.cursor() as q:
        q.execute(
            "INSERT INTO users(username,full_name,password_hash,google_form_officer) VALUES(%s,'Petugas A','unused','Petugas A')",
            ("bb_" + uuid.uuid4().hex[:12],),
        )
        uid = q.lastrowid
        c.commit()
    service = ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None)
    session = service.start_session(uid, str(int(uuid.uuid4().hex[:12], 16)), "2015", 75, "BAIK")
    with (
        patch("modules.google_form_handler.officer_choices", return_value=("Petugas A",)),
        patch("modules.storage_manager.STORAGE_ROOT", tmp_path),
    ):
        try:
            yield service, session, uid, tmp_path
        finally:
            with db.get_connection() as c, c.cursor() as q:
                q.execute("DELETE FROM arsip_siup WHERE user_id=%s", (uid,))
                q.execute("DELETE FROM archive_sessions WHERE assigned_user_id=%s", (uid,))
                q.execute("DELETE FROM audit_logs WHERE user_id=%s", (uid,))
                q.execute("DELETE FROM users WHERE id=%s", (uid,))
                c.commit()


def add(service, session, uid, index):
    row = service.create_draft(session["id"], uid, str(uuid.uuid4()))
    assert row["tahun"] == "2015"
    return service.verify_record(
        row["id"], uid, f"PT CONTOH {index}", "Jl. Contoh No. 1", "2016" if index == 25 else "2015", "BAIK"
    )


def receipt(job):
    return SimpleNamespace(
        status="SUBMITTED",
        idempotency_key=job["id"],
        payload_hash=job["payload_hash"],
        remote_response_id=None,
        attempted=True,
    )


def test_75_collection_freeze_retry40_restart50_atomic_numbers_and_recap(box):
    service, session, uid, tmp_path = box
    for number in range(1, 76):
        add(service, session, uid, number)
        assert service.session(session["id"], uid)["next_file_number"] == 1
    with db.get_connection() as c, c.cursor() as q:
        q.execute(
            "SELECT COUNT(*) AS n FROM form_submission_jobs j JOIN arsip_siup r ON r.id=j.record_id WHERE r.archive_session_id=%s",
            (session["id"],),
        )
        assert q.fetchone()["n"] == 0
    rows = service.records(session["id"], uid)
    assert rows[24]["tahun"] == "2016" and rows[25]["tahun"] == "2015"
    assert service.session(session["id"], uid)["default_year"] == "2015"
    with pytest.raises(ValueError):
        service.finalize_box_data(session["id"], uid, False)
    frozen = service.finalize_box_data(session["id"], uid, True)
    assert service.finalize_box_data(session["id"], uid, True)["batch_id"] == frozen["batch_id"]
    assert [r["provisional_file_number"] for r in service.records(session["id"], uid)] == list(range(1, 76))
    with pytest.raises(ValueError):
        service.create_draft(session["id"], uid, str(uuid.uuid4()))
    with pytest.raises(ValueError):
        service.update_defaults(session["id"], uid, "2016")
    with pytest.raises(ValueError):
        ProcessingQueue().enqueue(rows[0]["id"], uid)
    dispatch = FormDispatch(service, transport="browser")
    assert len(dispatch.enqueue_box(session["id"], uid)) == 75
    first_job = None
    for number in range(1, 76):
        job = dispatch.claim()
        assert job["record"]["provisional_file_number"] == number
        if first_job is None:
            first_job = job
        if number == 40:
            dispatch._record_result(
                job["id"],
                SimpleNamespace(
                    status="UNCERTAIN",
                    idempotency_key=job["id"],
                    payload_hash=job["payload_hash"],
                    attempted=True,
                ),
            )
            assert dispatch.claim() is None
            dispatch.retry_box(session["id"], uid)
            assert dispatch.claim() is None
            dispatch.reconcile(
                job["record_id"], uid, "NOT_SENT", "Pemeriksaan petugas memastikan respons belum masuk."
            )
            dispatch.retry_box(session["id"], uid)
            retried = dispatch.claim()
            assert retried["id"] != job["id"] and retried["record"]["provisional_file_number"] == 40
            job = retried
        dispatch._record_result(job["id"], receipt(job))
        dispatch.finalize(job["id"])
        if number == 50:
            service = ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None)
            dispatch = FormDispatch(service, transport="browser")
            assert service.session(session["id"], uid)["default_year"] == "2015"
        if number < 75:
            assert all(r["nomor_berkas"] is None for r in service.records(session["id"], uid))
            assert service.session(session["id"], uid)["next_file_number"] == 1
    dispatch.finalize(first_job["id"])
    rows = service.records(session["id"], uid)
    assert [r["nomor_berkas"] for r in rows] == list(range(1, 76))
    assert service.session(session["id"], uid)["next_file_number"] == 76
    with pytest.raises(ValueError):
        service.complete_session(session["id"], uid, True)
    with patch("modules.excel_handler.rebuild_excel_from_records", side_effect=OSError("synthetic failure")):
        with pytest.raises(ValueError):
            service.finish_box_outputs(session["id"])
    assert service.session(session["id"], uid)["recap_status"] == "FAILED"
    assert dispatch.claim() is None
    service.retry_box_outputs(session["id"], uid)
    assert dispatch.run_once()
    ready = service.session(session["id"], uid)
    assert ready["workflow_stage"] == "READY_TO_CLOSE" and Path(ready["recap_path"]).is_file()
    assert service.complete_session(session["id"], uid, True)["status"] == "COMPLETED"
    following = service.start_session(uid, "000" + str(int(uuid.uuid4().hex[:10], 16)), "2016")
    assert following["next_file_number"] == 1 and following["submission_mode"] == "BOX_BATCH"


@pytest.mark.parametrize("count", [2, 60, 80, 81])
def test_variable_box_count_is_estimate_only(box, count):
    service, session, uid, _ = box
    for number in range(count):
        add(service, session, uid, number)
    assert service.session(session["id"], uid)["status"] == "ACTIVE"
    result = service.finalize_box_data(session["id"], uid, True)
    assert result["batch_record_count"] == count and result["status"] == "ACTIVE"


def test_unverified_record_and_frozen_edit_guards(box):
    service, session, uid, _ = box
    row = add(service, session, uid, 1)
    draft = service.create_draft(session["id"], uid, str(uuid.uuid4()))
    with pytest.raises(ValueError):
        service.finalize_box_data(session["id"], uid, True)
    service.verify_record(draft["id"], uid, "PT DUA", "Jl. Contoh", "2015", "BAIK")
    service.finalize_box_data(session["id"], uid, True)
    for action in [
        lambda: service.save_corrections(row["id"], uid, "PT GANTI", "Jl. Ganti", "2015", "BAIK"),
        lambda: service.reorder_queue(session["id"], uid, [draft["id"], row["id"]]),
        lambda: service.discard_draft(row["id"], uid, "test"),
    ]:
        with pytest.raises(ValueError):
            action()


def test_parallel_freeze_start_and_last_confirmation_are_idempotent(box):
    from concurrent.futures import ThreadPoolExecutor

    service, session, uid, _ = box
    for index in range(2):
        add(service, session, uid, index)
    with ThreadPoolExecutor(max_workers=6) as pool:
        frozen = list(pool.map(lambda _: service.finalize_box_data(session["id"], uid, True), range(6)))
    assert len({s["batch_id"] for s in frozen}) == 1
    dispatch = FormDispatch(service, transport="browser")
    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = list(pool.map(lambda _: dispatch.enqueue_box(session["id"], uid), range(6)))
    assert all({r["id"] for r in group} == {r["id"] for r in jobs[0]} for group in jobs)
    for index in range(2):
        job = dispatch.claim()
        dispatch._record_result(job["id"], receipt(job))
        if index == 0:
            dispatch.finalize(job["id"])
    with ThreadPoolExecutor(max_workers=6) as pool:
        final = list(pool.map(lambda _: dispatch.finalize(job["id"]), range(6)))
    assert all(r["nomor_berkas"] == 2 for r in final)
    assert service.session(session["id"], uid)["next_file_number"] == 3
    with db.get_connection() as c, c.cursor() as q:
        q.execute(
            "SELECT COUNT(*) AS n FROM audit_logs WHERE user_id=%s AND action='SUBMISSION_CONFIRMED'", (uid,)
        )
        assert q.fetchone()["n"] == 2


def test_all_terminal_legacy_box_cannot_be_converted_into_unclosable_batch(box):
    service, session, uid, _ = box
    row = add(service, session, uid, 1)
    with db.get_connection() as c, c.cursor() as q:
        q.execute("UPDATE archive_sessions SET submission_mode='PER_RECORD' WHERE id=%s", (session["id"],))
        c.commit()
    service.prepare_submission(row["id"], uid)
    service.mark_form_opened(row["id"], uid)
    service.confirm_submission(row["id"], uid)
    with pytest.raises(ValueError):
        service.convert_to_box_batch(session["id"], uid)
    assert service.session(session["id"], uid)["submission_mode"] == "PER_RECORD"
    assert service.complete_session(session["id"], uid, True)["status"] == "COMPLETED"
