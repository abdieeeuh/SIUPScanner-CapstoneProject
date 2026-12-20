"""Frozen box policies are enforced before submission or destructive changes."""
from contextlib import contextmanager
from copy import deepcopy
from unittest.mock import Mock, patch

import pytest
from modules.archive_numbering import WorkflowError
from modules.archive_session_manager import ArchiveService
from modules.box_batch_manager import CONFIRMED


def box_service(changes=None, records=None):
    service = ArchiveService(connection_factory=Mock(side_effect=AssertionError('Unexpected database access')))
    cursor = Mock(); cursor.fetchone.return_value = None
    @contextmanager
    def transaction(): yield cursor
    service._transaction = transaction
    session = {'id': 2, 'assigned_user_id': 1, 'status': 'ACTIVE', 'submission_mode': 'BOX_BATCH',
               'workflow_stage': 'COLLECTING', 'next_file_number': 1, 'batch_id': 'frozen',
               'batch_initial_file_number': 1, 'batch_record_count': 1,
               'recap_status': 'PENDING', 'box_number': '00125', **(changes or {})}
    row = {'id': 3, 'google_form_status': 'VERIFIED', 'verification_status': 'TERVERIFIKASI',
           'provisional_file_number': None, 'nomor_berkas': None}
    rows = [row] if records is None else records
    user = {'id': 1, 'username': 'synthetic', 'role': 'user'}
    service._user = Mock(return_value=user); service._session = Mock(return_value=session)
    service._batch_rows = Mock(return_value=rows); service._update = Mock(); service._audit = Mock()
    service._check_submission = Mock(); service._fetch_record = Mock(return_value=row)
    return service, cursor, session, rows, user


def confirmed_record(**changes):
    return {'id': 3, 'google_form_status': CONFIRMED, 'provisional_file_number': 1,
            'nomor_berkas': 1, **changes}


def test_finalization_requires_box_batch_mode():
    service, cursor, *_ = box_service({'submission_mode': 'PER_RECORD'})
    with pytest.raises(WorkflowError): service.finalize_box_data(2, 1, physical_complete=True)
    service._update.assert_not_called(); service._audit.assert_not_called()
    assert not cursor.execute.called


def test_finalization_refuses_unresolved_existing_outbox_evidence():
    service, cursor, *_ = box_service()
    cursor.fetchone.side_effect = [None, {'id': 'existing-attempt'}]
    with pytest.raises(WorkflowError): service.finalize_box_data(2, 1, physical_complete=True)
    service._update.assert_not_called(); service._audit.assert_not_called()
    assert len(cursor.execute.call_args_list) == 2


def test_repeating_freeze_returns_same_manifest_without_reallocating():
    service, cursor, session, *_ = box_service({'workflow_stage': 'FINALIZED'}, [confirmed_record()])
    before = deepcopy(session)
    assert service.finalize_box_data(2, 1, physical_complete=True) == before
    service._update.assert_not_called(); service._audit.assert_not_called()
    assert not cursor.execute.called


@pytest.mark.parametrize('foreign_record,stage', [(True, 'SUBMITTING'), (False, 'FINALIZED')])
def test_receipts_outside_frozen_batch_or_before_dispatch_cannot_allocate(foreign_record, stage):
    record = confirmed_record(google_form_status='BATCH_READY', nomor_berkas=None)
    service, cursor, session, *_ = box_service({'workflow_stage': stage}, [record])
    with pytest.raises(WorkflowError):
        service._batch_receipt(cursor, session, {**record, 'id': 99} if foreign_record else record,
                               'BROWSER', None, 1)
    service._update.assert_not_called(); service._audit.assert_not_called()
    assert not cursor.execute.called


@pytest.mark.parametrize('session_changes,record_changes', [
    ({'workflow_stage': 'FINALIZING', 'next_file_number': 1}, {}),
    ({'workflow_stage': 'READY_TO_CLOSE', 'next_file_number': 2}, {'nomor_berkas': None}),
    ({'workflow_stage': 'SUBMITTING', 'next_file_number': 2}, {'nomor_berkas': None}),
    ({'workflow_stage': 'SUBMITTING'}, {}),
])
def test_numbering_conflict_preserves_confirmed_evidence(session_changes, record_changes):
    record = confirmed_record(**record_changes)
    service, cursor, session, *_ = box_service(session_changes, [record])
    before = deepcopy(record)
    with pytest.raises(WorkflowError): service._finalize_batch_numbers(cursor, session, [record])
    assert record == before
    service._update.assert_not_called(); assert not cursor.execute.called


@pytest.mark.parametrize('session', [None, {'workflow_stage': 'SUBMITTING'}, {'workflow_stage': 'FINALIZING', 'output_running': 1}])
def test_output_worker_does_not_steal_other_lease_or_run_before_confirmation(session):
    service, cursor, *_ = box_service()
    cursor.fetchone.return_value = session
    with patch.object(service, '_write_box_outputs') as write:
        assert service.finish_box_outputs(2) == session
    write.assert_not_called(); assert len(cursor.execute.call_args_list) == 1


def test_output_worker_refuses_partially_confirmed_frozen_records():
    record = confirmed_record(google_form_status='AUTO_UNCERTAIN', nomor_berkas=None)
    service, cursor, session, *_ = box_service({'workflow_stage': 'FINALIZING'}, [record])
    cursor.fetchone.return_value = session
    with patch.object(service, '_write_box_outputs') as write, pytest.raises(WorkflowError):
        service.finish_box_outputs(2)
    write.assert_not_called()
    assert not any(call.args[0].startswith('UPDATE') for call in cursor.execute.call_args_list)


@pytest.mark.parametrize('stage,status', [('COLLECTING', 'PENDING'), ('SUBMITTING', 'FAILED'), ('FINALIZING', 'PROCESSING')])
def test_recap_retry_requires_failed_output_stage(stage, status):
    service, cursor, *_ = box_service({'workflow_stage': stage, 'recap_status': status})
    with pytest.raises(WorkflowError): service.retry_box_outputs(2, 1)
    assert not cursor.execute.called; service._audit.assert_not_called()


def test_closing_completed_box_is_idempotent():
    service, cursor, session, *_ = box_service({'status': 'COMPLETED', 'workflow_stage': 'CLOSED'})
    assert service.close_box_batch(2, 1) == session
    assert not cursor.execute.called; service._audit.assert_not_called()


def test_restore_review_barrier_blocks_box_closure_even_with_valid_recap():
    service, cursor, *_ = box_service({'restore_review_required': 1, 'workflow_stage': 'READY_TO_CLOSE', 'recap_status': 'READY'})
    with patch.object(service, '_good_recap', return_value=True) as good, pytest.raises(WorkflowError):
        service.close_box_batch(2, 1)
    good.assert_not_called(); assert not cursor.execute.called


def test_closing_requires_every_record_confirmed_and_finally_numbered():
    service, cursor, *_ = box_service({'workflow_stage': 'READY_TO_CLOSE', 'recap_status': 'READY'}, [confirmed_record(nomor_berkas=None)])
    with pytest.raises(WorkflowError): service.close_box_batch(2, 1)
    assert not cursor.execute.called; service._audit.assert_not_called()


def test_existing_batch_conversion_preserves_current_manifest():
    service, cursor, session, *_ = box_service()
    assert service.convert_to_box_batch(2, 1) == session
    assert not cursor.execute.called; service._audit.assert_not_called()


@pytest.mark.parametrize('rows', [
    [confirmed_record()],
    [confirmed_record(google_form_status='DISCARDED')],
    [confirmed_record(google_form_status='FORM_OPENED', nomor_berkas=None)],
    [confirmed_record(google_form_status='VERIFIED', nomor_berkas=None)],
])
def test_legacy_conversion_cannot_reopen_finished_or_unresolved_submission(rows):
    service, cursor, *_ = box_service({'submission_mode': 'PER_RECORD'}, rows)
    with pytest.raises(WorkflowError): service.convert_to_box_batch(2, 1)
    assert not cursor.execute.called; service._audit.assert_not_called()


def test_legacy_conversion_detects_unresolved_dispatch_job():
    service, cursor, *_ = box_service({'submission_mode': 'PER_RECORD'})
    cursor.fetchone.return_value = {'id': 'unresolved-attempt'}
    with pytest.raises(WorkflowError): service.convert_to_box_batch(2, 1)
    assert not any(call.args[0].startswith('UPDATE') for call in cursor.execute.call_args_list)
    service._audit.assert_not_called()


def test_restored_box_review_requires_reason_before_any_database_access():
    service, cursor, *_ = box_service()
    with pytest.raises(WorkflowError): service.acknowledge_restored_box(2, 1, 'short')
    service._user.assert_not_called(); assert not cursor.execute.called


def test_restore_review_uses_session_ownership_and_audits_the_reason():
    service, cursor, session, _, user = box_service({'restore_review_required': 1})
    reason = 'Checked original form responses and preserved receipts.'
    assert service.acknowledge_restored_box(2, 1, reason) == session
    service._session.assert_any_call(cursor, 2, user, admin_read=True)
    cursor.execute.assert_called_once_with('UPDATE archive_sessions SET restore_review_required=0 WHERE id=%s', (2,))
    service._audit.assert_called_once_with(cursor, user, 'RESTORE_REVIEWED', '2', reason)


def test_restore_review_does_not_clear_flag_when_authorization_rejects_owner():
    service, cursor, *_ = box_service()
    service._session.side_effect = WorkflowError('Boks ini ditugaskan kepada petugas lain.')
    with pytest.raises(WorkflowError): service.acknowledge_restored_box(2, 9, 'Checked form responses.')
    assert not cursor.execute.called; service._audit.assert_not_called()


def test_batch_status_polling_does_not_request_raw_document_content():
    service, cursor, session, rows, _ = box_service()
    cursor.fetchall.return_value = rows
    assert service.box_batch_status(2, 1) == (session, rows)
    sql = cursor.execute.call_args.args[0]
    assert 'raw_ocr' not in sql and 'original_ai_output' not in sql and 'original_document_path' not in sql
    assert 'google_form_status' in sql and 'ORDER BY queue_order,id' in sql


def test_finalization_waits_for_outstanding_document_processing():
    service, cursor, *_ = box_service()
    cursor.fetchone.return_value = {'id': 'processing-job'}
    with pytest.raises(WorkflowError): service.finalize_box_data(2, 1, physical_complete=True)
    service._update.assert_not_called(); service._audit.assert_not_called()
    assert len(cursor.execute.call_args_list) == 1


def test_legacy_conversion_keeps_confirmed_history_and_current_drafts_unchanged():
    rows = [confirmed_record(), {'id': 4, 'google_form_status': 'VERIFIED', 'provisional_file_number': None, 'nomor_berkas': None}]
    original = deepcopy(rows)
    service, cursor, session, _, user = box_service({'submission_mode': 'PER_RECORD', 'next_file_number': 2}, rows)
    assert service.convert_to_box_batch(2, 1) == session
    assert rows == original
    assert cursor.execute.call_args.args == ("UPDATE archive_sessions SET submission_mode='BOX_BATCH',workflow_stage='COLLECTING' WHERE id=%s", (2,))
    service._audit.assert_called_once_with(cursor, user, 'BOX_BATCH_ENABLED', '2')
    service._update.assert_not_called()
