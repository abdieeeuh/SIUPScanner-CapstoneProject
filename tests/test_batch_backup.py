"""Restore quarantine and recap rebasing on synthetic local data only."""

from copy import deepcopy
import io
from pathlib import Path
import pytest
from openpyxl import Workbook

from modules.backup_manager import TABLES, prepare_restore_state
from modules.form_dispatch import snapshot_hash
from modules.excel_handler import COLUMNS


def fixture_dump():
    dump = {table: [] for table in TABLES}
    dump["users"] = [{"id": 1, "username": "synthetic", "role": "petugas"}]
    dump["archive_sessions"] = [
        {
            "id": 7,
            "assigned_user_id": 1,
            "status": "ACTIVE",
            "submission_mode": "BOX_BATCH",
            "workflow_stage": "FINALIZED",
            "batch_id": "synthetic-batch",
            "batch_initial_file_number": 1,
            "batch_record_count": 1,
            "recap_status": "PENDING",
            "recap_path": None,
            "recap_lease_token": None,
            "recap_lease_expires_at": None,
        }
    ]
    dump["arsip_siup"] = [
        {
            "id": 11,
            "archive_session_id": 7,
            "user_id": 1,
            "queue_order": 1,
            "google_form_status": "BATCH_READY",
            "verification_status": "TERVERIFIKASI",
            "nomor_berkas": None,
            "provisional_file_number": 1,
            "officer_form_mapping_snapshot": "Synthetic Officer",
            "petugas": "Synthetic Officer",
            "uraian_informasi": "PT SYNTHETIC",
            "alamat": "Jl. Synthetic",
            "tahun": "2015",
            "tingkat_perkembangan": "BAIK",
            "jumlah": 1,
            "nomor_boks": "125",
        }
    ]
    return dump


def workbook():
    wb = Workbook()
    wb.active.append(COLUMNS)
    wb.active.append(["Synthetic Officer", "PT SYNTHETIC", "Jl. Synthetic", "2015", "BAIK", 1, "125", 1, ""])
    output = io.BytesIO()
    wb.save(output)
    wb.close()
    return output.getvalue()


def test_frozen_records_without_attempts_are_quarantined_and_inputs_unchanged(tmp_path):
    dump = fixture_dump()
    original = deepcopy(dump)
    restored = prepare_restore_state(dump, tmp_path / "old", tmp_path / "new", {})
    assert dump == original
    session = restored["archive_sessions"][0]
    row = restored["arsip_siup"][0]
    job = restored["form_submission_jobs"][0]
    assert session["restore_review_required"] == 1 and session["workflow_stage"] == "RECONCILIATION"
    assert (
        row["google_form_status"] == "AUTO_UNCERTAIN"
        and row["provisional_file_number"] == 1
        and row["nomor_berkas"] is None
    )
    assert job["status"] == "UNCERTAIN" and job["payload_hash"] == snapshot_hash(row)
    assert (
        job["attempted_at"] is None
        and job["remote_response_id"] is None
        and job["confirmation_method"] is None
    )


@pytest.mark.parametrize("status", ["QUEUED", "RUNNING", "NOT_SENT", "UNCERTAIN"])
def test_stale_queued_running_or_not_sent_attempt_never_auto_replays(tmp_path, status):
    dump = fixture_dump()
    dump["archive_sessions"][0]["workflow_stage"] = "SUBMITTING"
    dump["arsip_siup"][0]["google_form_status"] = "AUTO_QUEUED"
    dump["form_submission_jobs"] = [
        {
            "id": "existing-attempt",
            "record_id": 11,
            "user_id": 1,
            "transport": "browser",
            "payload_hash": "original-hash",
            "status": status,
            "lease_expires_at": "2026-12-10 10:00:00",
        }
    ]
    restored = prepare_restore_state(dump, None, tmp_path, {})
    jobs = restored["form_submission_jobs"]
    assert len(jobs) == 1 and jobs[0]["id"] == "existing-attempt" and jobs[0]["status"] == "UNCERTAIN"
    assert jobs[0]["lease_expires_at"] is None
    assert restored["arsip_siup"][0]["google_form_status"] == "AUTO_UNCERTAIN"


def test_only_latest_inactive_attempt_becomes_active_quarantine(tmp_path):
    dump = fixture_dump()
    dump["form_submission_jobs"] = [
        {"id": key, "record_id": 11, "user_id": 1, "status": "NOT_SENT", "created_at": date}
        for key, date in [("old", "2026-01-01"), ("new", "2026-02-01")]
    ]
    restored = prepare_restore_state(dump, None, tmp_path, {})
    assert [job["status"] for job in restored["form_submission_jobs"]] == ["NOT_SENT", "UNCERTAIN"]


def test_valid_submitted_receipt_and_partial_confirmation_are_preserved(tmp_path):
    dump = fixture_dump()
    row = dump["arsip_siup"][0]
    row["google_form_status"] = "SUBMISSION_CONFIRMED"
    dump["form_submission_jobs"] = [
        {
            "id": "accepted",
            "record_id": 11,
            "user_id": 1,
            "status": "SUBMITTED",
            "confirmation_method": "BROWSER_CONFIRMED",
            "remote_response_id": None,
        }
    ]
    restored = prepare_restore_state(dump, None, tmp_path, {})
    assert restored["arsip_siup"][0]["google_form_status"] == "SUBMISSION_CONFIRMED"
    assert restored["arsip_siup"][0]["nomor_berkas"] is None
    assert restored["form_submission_jobs"][0]["status"] == "SUBMITTED"
    assert len(restored["form_submission_jobs"]) == 1


def test_persisted_receipt_before_local_confirmation_remains_recoverable(tmp_path):
    dump = fixture_dump()
    dump["arsip_siup"][0]["google_form_status"] = "AUTO_SUBMITTING"
    dump["form_submission_jobs"] = [
        {
            "id": "accepted",
            "record_id": 11,
            "user_id": 1,
            "status": "SUBMITTED",
            "confirmation_method": "BROWSER_CONFIRMED",
            "remote_response_id": None,
        }
    ]
    restored = prepare_restore_state(dump, None, tmp_path, {})
    assert restored["form_submission_jobs"][0]["status"] == "SUBMITTED"
    assert restored["arsip_siup"][0]["google_form_status"] == "AUTO_SUBMITTING"


def test_collecting_draft_keeps_number_empty_and_requires_restore_review(tmp_path):
    dump = fixture_dump()
    dump["archive_sessions"][0]["workflow_stage"] = "COLLECTING"
    dump["arsip_siup"][0].update(google_form_status="DRAFT", provisional_file_number=None)
    restored = prepare_restore_state(dump, None, tmp_path, {})
    assert restored["archive_sessions"][0]["restore_review_required"] == 1
    assert restored["arsip_siup"][0]["google_form_status"] == "DRAFT"
    assert restored["arsip_siup"][0]["provisional_file_number"] is None
    assert not restored["form_submission_jobs"]


def test_old_manual_opened_record_is_also_quarantined(tmp_path):
    dump = fixture_dump()
    dump["archive_sessions"][0].update(submission_mode="PER_RECORD", workflow_stage="COLLECTING")
    dump["arsip_siup"][0]["google_form_status"] = "FORM_OPENED"
    restored = prepare_restore_state(dump, None, tmp_path, {})
    assert restored["arsip_siup"][0]["google_form_status"] == "AUTO_UNCERTAIN"
    assert restored["form_submission_jobs"][0]["status"] == "UNCERTAIN"


def test_valid_recap_is_rebased_and_old_leases_are_cleared(tmp_path):
    old = tmp_path / "old"
    new = tmp_path / "restored"
    relative = Path("125/rekap_125.xlsx")
    dump = fixture_dump()
    session = dump["archive_sessions"][0]
    session.update(
        workflow_stage="READY_TO_CLOSE",
        recap_status="READY",
        recap_path=str(old / relative),
        recap_lease_token="expired-worker",
        recap_lease_expires_at="2026-12-10 12:00:00",
    )
    dump["arsip_siup"][0].update(google_form_status="SUBMISSION_CONFIRMED", nomor_berkas=1)
    restored = prepare_restore_state(dump, old, new, {(new / relative).resolve(): workbook()})
    session = restored["archive_sessions"][0]
    assert (
        session["recap_path"] == str((new / relative).resolve())
        and session["workflow_stage"] == "READY_TO_CLOSE"
    )
    assert (
        session["recap_status"] == "READY"
        and session["recap_lease_token"] is None
        and session["recap_lease_expires_at"] is None
    )


@pytest.mark.parametrize("problem", ["missing", "outside", "corrupt", "processing"])
def test_missing_invalid_or_inflight_recap_retries_outputs_without_resending(tmp_path, problem):
    old = tmp_path / "old"
    new = tmp_path / "restored"
    relative = Path("125/rekap.xlsx")
    dump = fixture_dump()
    session = dump["archive_sessions"][0]
    session.update(workflow_stage="READY_TO_CLOSE", recap_status="READY", recap_path=str(old / relative))
    dump["arsip_siup"][0].update(google_form_status="SUBMISSION_CONFIRMED", nomor_berkas=1)
    outputs = {(new / relative).resolve(): workbook()}
    if problem == "missing":
        outputs = {}
    if problem == "outside":
        session["recap_path"] = str(tmp_path / "outside.xlsx")
    if problem == "corrupt":
        outputs = {(new / relative).resolve(): b"not-an-excel-file"}
    if problem == "processing":
        session["recap_status"] = "PROCESSING"
    restored = prepare_restore_state(dump, old, new, outputs)
    session = restored["archive_sessions"][0]
    assert (
        session["workflow_stage"] == "FINALIZING"
        and session["recap_status"] == "FAILED"
        and session["recap_failure"]
    )
    assert restored["arsip_siup"][0]["nomor_berkas"] == 1
    assert not restored["form_submission_jobs"]


def test_header_only_recap_is_not_trusted_when_confirmed_rows_exist(tmp_path):
    dump = fixture_dump()
    old, new = tmp_path / "old", tmp_path / "new"
    path = Path("125/recap.xlsx")
    dump["archive_sessions"][0].update(workflow_stage="READY_TO_CLOSE", recap_status="READY", recap_path=str(old/path))
    dump["arsip_siup"][0].update(google_form_status="SUBMISSION_CONFIRMED", nomor_berkas=1)
    wb = Workbook(); wb.active.append(COLUMNS)
    raw = io.BytesIO(); wb.save(raw); wb.close()
    restored = prepare_restore_state(dump, old, new, {(new/path).resolve(): raw.getvalue()})
    assert restored["archive_sessions"][0]["recap_status"] == "FAILED"
    assert restored["arsip_siup"][0]["nomor_berkas"] == 1
