"""Crash recovery and explicit box-control boundaries; no network/database calls."""
from contextlib import contextmanager
from unittest.mock import Mock, patch

import pytest
from modules.archive_numbering import WorkflowError
from modules.archive_session_manager import ArchiveService
from modules.form_dispatch import FormDispatch, snapshot_hash


def fixture(stage='FINALIZED'):
    service = ArchiveService(connection_factory=Mock())
    cur = Mock(); cur.fetchone.return_value = None
    @contextmanager
    def transaction():
        yield cur
    service._transaction = transaction
    session = {'id': 2, 'assigned_user_id': 1, 'status': 'ACTIVE', 'submission_mode': 'BOX_BATCH',
               'workflow_stage': stage, 'batch_id': 'box', 'batch_initial_file_number': 1,
               'batch_record_count': 1, 'next_file_number': 1}
    user = {'id': 1, 'role': 'user'}
    row = {'id': 3, 'google_form_status': 'BATCH_READY', 'provisional_file_number': 1,
           'nomor_berkas': None}
    service._user = Mock(return_value=user)
    service._session = Mock(return_value=session)
    service._batch_rows = Mock(return_value=[row])
    service._update = Mock(); service._audit = Mock()
    return service, cur, session, row, user


def test_unfinalize_clears_reserved_numbers_and_returns_to_collection():
    service, cur, _, _, _ = fixture()
    service.unfinalize_box(2, 1, 'Hardfile fisik tertinggal')
    service._update.assert_called_once_with(cur, 3, {'provisional_file_number': None, 'google_form_status': 'VERIFIED'})
    assert any("workflow_stage='COLLECTING'" in item.args[0] for item in cur.execute.call_args_list)


@pytest.mark.parametrize('stage', ['SUBMITTING', 'RECONCILIATION', 'FINALIZING', 'CLOSED'])
def test_unfinalize_refuses_any_batch_that_has_started(stage):
    service, _, _, _, _ = fixture(stage)
    with pytest.raises(WorkflowError):
        service.unfinalize_box(2, 1, 'Hardfile fisik tertinggal')
    service._update.assert_not_called()


def test_unfinalize_refuses_persisted_attempt_even_if_stage_is_corrupted():
    service, cur, _, _, _ = fixture()
    cur.fetchone.return_value = {'id': 'persisted-attempt'}
    with pytest.raises(WorkflowError):
        service.unfinalize_box(2, 1, 'Hardfile fisik tertinggal')
    service._update.assert_not_called()


def test_recovery_reapplies_uncertain_status_without_sending():
    service, cur, _, _, _ = fixture()
    cur.fetchall.return_value = [{'id': 'old-attempt', 'status': 'UNCERTAIN'}]
    dispatch = FormDispatch(service)
    with patch.object(dispatch, '_apply_failure') as apply:
        assert dispatch._recover_failure()
    apply.assert_called_once_with('old-attempt', 'UNCERTAIN')


def test_takeover_requires_active_administrator_and_reason():
    service, _, _, _, _ = fixture('RECONCILIATION')
    with pytest.raises(WorkflowError):
        service.takeover_batch(2, 1, 'Petugas dinonaktifkan')
    service._audit.assert_not_called()


def test_takeover_keeps_historical_owner_and_snapshots():
    service, cur, _, _, _ = fixture('RECONCILIATION')
    service._user.return_value = {'id': 7, 'role': 'admin'}
    service.takeover_batch(2, 7, 'Petugas dinonaktifkan')
    queries = [item.args[0] for item in cur.execute.call_args_list]
    assert any('batch_dispatch_user_id=%s' in sql for sql in queries)
    assert not any('assigned_user_id=' in sql or 'officer_name_snapshot=' in sql for sql in queries)
    service._update.assert_not_called()


@pytest.mark.parametrize('reason', ['', 'short'])
def test_box_control_requires_a_meaningful_audit_reason(reason):
    service, _, _, _, _ = fixture()
    for method in (service.unfinalize_box, service.takeover_batch):
        with pytest.raises(WorkflowError):
            method(2, 1, reason)


@pytest.mark.parametrize('changes', [
    {'submission_mode': 'PER_RECORD'}, {'status': 'PAUSED'},
    {'workflow_stage': 'COLLECTING'}, {'restore_review_required': 1},
])
def test_takeover_refuses_ineligible_or_unreviewed_session(changes):
    service, _, session, _, _ = fixture()
    session.update(changes)
    service._user.return_value = {'id': 7, 'role': 'admin'}
    with pytest.raises(WorkflowError):
        service.takeover_batch(2, 7, 'Pengambilalihan resmi')
    service._audit.assert_not_called()


def test_delegate_uses_frozen_mapping_without_mutating_admin_identity():
    session = {'assigned_user_id': 1, 'batch_dispatch_user_id': 7}
    actor = {'id': 7, 'role': 'admin', 'google_form_officer': 'Admin'}
    historical = {'officer_form_mapping_snapshot': 'Petugas Historis'}
    assert FormDispatch._dispatch_actor(session, actor, historical)['google_form_officer'] == 'Petugas Historis'
    assert actor['google_form_officer'] == 'Admin'
    assert FormDispatch._dispatch_actor(session, actor) is actor


@pytest.mark.parametrize('actor,row,delegate', [
    ({'id': 7, 'role': 'admin'}, {'officer_form_mapping_snapshot': 'Officer'}, None),
    ({'id': 7, 'role': 'user'}, {'officer_form_mapping_snapshot': 'Officer'}, 7),
    ({'id': 7, 'role': 'admin'}, {'officer_form_mapping_snapshot': None}, 7),
])
def test_delegate_requires_explicit_authorization_and_historical_mapping(actor, row, delegate):
    with pytest.raises(WorkflowError):
        FormDispatch._dispatch_actor({'assigned_user_id': 1, 'batch_dispatch_user_id': delegate}, actor, row)


def test_finalization_summary_reports_integrity_failures_without_document_text():
    service, cur, session, _, _ = fixture('COLLECTING')
    session['box_number'] = '00125'
    cur.fetchall.return_value = [
        {'id': 3, 'verification_status': 'TERVERIFIKASI', 'google_form_status': 'VERIFIED', 'document_hash': 'same'},
        {'id': 4, 'verification_status': 'PERLU_DIPERIKSA', 'google_form_status': 'DRAFT', 'document_hash': 'same'},
        {'id': 5, 'google_form_status': 'DISCARDED'},
    ]
    service.document_validator = Mock(side_effect=[None, ValueError('sensitive full path')])
    summary = service.finalization_summary(2, 1, physical_count=3)
    assert summary['total'] == 2 and summary['validated'] == 1 and summary['unfinished'] == 1
    assert summary['potential_duplicate_groups'] == [[3, 4]]
    assert summary['provisional_numbers'] == [1, 2]
    assert not summary['originals_complete'] and not summary['physical_count_matches']
    assert 'sensitive' not in str(summary)


def test_failure_recovery_is_idle_without_unapplied_evidence():
    service, cur, _, _, _ = fixture()
    cur.fetchall.return_value = []
    dispatch = FormDispatch(service)
    with patch.object(dispatch, '_apply_failure') as apply:
        assert not dispatch._recover_failure()
    apply.assert_not_called()


@pytest.fixture
def isolated_batch():
    import os
    import uuid
    from modules import db_manager as db
    if os.getenv('ARSIP_MYSQL_TEST') != '1':
        pytest.skip('Dedicated disposable MySQL required')
    assert db.MYSQL_DATABASE == 'arsip_test' and db.MYSQL_PORT == 13306
    users = []
    with db.get_connection() as conn, conn.cursor() as cur:
        for role in ('petugas', 'admin'):
            cur.execute("INSERT INTO users(username,full_name,password_hash,role,google_form_officer) "
                        "VALUES(%s,'Petugas Historis','unused',%s,'Petugas Historis')",
                        ('batch_integrity_' + uuid.uuid4().hex[:12], role))
            users.append(cur.lastrowid)
        conn.commit()
    # These tests isolate state/authorization; originals are covered by storage tests.
    service = ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None,
                             submission_validator=lambda row: None)
    session = service.start_session(users[0], '00' + str(int(uuid.uuid4().hex[:10], 16)), '2015')
    draft = service.create_draft(session['id'], users[0], str(uuid.uuid4()))
    row = service.verify_record(draft['id'], users[0], 'PT Sintetis', 'Jl. Contoh 1', '2015', 'BAIK')
    try:
        with patch('modules.form_dispatch.canonical_payload', side_effect=lambda r: ({}, snapshot_hash(r))):
            yield service, session, row, users[0], users[1]
    finally:
        with db.get_connection() as conn, conn.cursor() as cur:
            cur.execute('DELETE FROM arsip_siup WHERE archive_session_id=%s', (session['id'],))
            cur.execute('DELETE FROM archive_sessions WHERE id=%s', (session['id'],))
            for uid in users:
                cur.execute('DELETE FROM audit_logs WHERE user_id=%s', (uid,))
                cur.execute('DELETE FROM users WHERE id=%s', (uid,))
            conn.commit()


def test_isolated_sql_unfinalize_preserves_record_identity_and_allows_missing_hardfile(isolated_batch):
    service, session, row, uid, _ = isolated_batch
    service.finalize_box_data(session['id'], uid, True)
    service.unfinalize_box(session['id'], uid, 'Satu hardfile tertinggal')
    existing = service.records(session['id'], uid)[0]
    assert existing['draft_id'] == row['draft_id']
    assert existing['provisional_file_number'] is None and existing['google_form_status'] == 'VERIFIED'
    import uuid
    assert service.create_draft(session['id'], uid, str(uuid.uuid4()))['archive_session_id'] == session['id']


def test_isolated_sql_takeover_inactive_officer_sends_historical_identity(isolated_batch):
    from modules import db_manager as db
    service, session, row, uid, admin = isolated_batch
    service.finalize_box_data(session['id'], uid, True)
    dispatch = FormDispatch(service, transport='browser')
    dispatch.enqueue_box(session['id'], uid)
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute('UPDATE users SET is_active=0 WHERE id=%s', (uid,)); conn.commit()
    service.takeover_batch(session['id'], admin, 'Petugas sudah dinonaktifkan')
    job = dispatch.claim()
    assert job['user_id'] == admin and job['record']['user_id'] == uid
    assert job['record']['officer_form_mapping_snapshot'] == 'Petugas Historis'
    assert job['record']['nomor_berkas'] is None


def test_isolated_sql_crash_after_uncertain_job_commit_recovers_without_remote_retry(isolated_batch):
    from modules import db_manager as db
    service, session, row, uid, _ = isolated_batch
    service.finalize_box_data(session['id'], uid, True)
    dispatch = FormDispatch(service, transport='browser')
    dispatch.enqueue_box(session['id'], uid)
    job = dispatch.claim()
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE form_submission_jobs SET status='UNCERTAIN',finished_at=NOW() WHERE id=%s", (job['id'],))
        conn.commit()
    dispatch.recover_expired()
    assert service.records(session['id'], uid)[0]['google_form_status'] == 'AUTO_UNCERTAIN'
    assert dispatch.claim() is None


def test_isolated_sql_historical_failure_cannot_break_explicit_retry(isolated_batch):
    from types import SimpleNamespace
    service, session, _, uid, _ = isolated_batch
    service.finalize_box_data(session['id'], uid, True)
    dispatch = FormDispatch(service, transport='browser')
    dispatch.enqueue_box(session['id'], uid)
    old = dispatch.claim()
    dispatch._record_result(old['id'], SimpleNamespace(status='NOT_SENT', attempted=False,
        idempotency_key=old['id'], payload_hash=old['payload_hash'], remote_response_id=None))
    dispatch.retry_box(session['id'], uid)
    dispatch.recover_expired()
    new = dispatch.claim()
    assert new and not new.get('skipped') and new['id'] != old['id']
    dispatch._apply_failure(old['id'], 'NOT_SENT')
    assert service.records(session['id'], uid)[0]['google_form_status'] == 'AUTO_SUBMITTING'
