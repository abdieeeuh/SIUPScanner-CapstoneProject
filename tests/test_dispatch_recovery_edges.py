"""Submission boundary failures must preserve evidence and avoid network replay."""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
import html
from pathlib import Path

import pytest
from modules.archive_numbering import WorkflowError
from modules.form_dispatch import FormDispatch, configured_transport, client_for, snapshot_hash
from modules.browser_submission import BrowserFormClient, _BeforeClickError
from modules.google_form_handler import LABELS


def boundary(session=None, record=None):
    cur=Mock();cur.fetchone.return_value=None
    service=Mock()
    @contextmanager
    def transaction():yield cur
    service._transaction=transaction
    session={'id':2,'status':'ACTIVE','submission_mode':'PER_RECORD','workflow_stage':'COLLECTING','next_file_number':1,**(session or {})}
    record={'id':3,'archive_session_id':2,'google_form_status':'SUBMISSION_PENDING','provisional_file_number':1,'nomor_berkas':None,**(record or {})}
    user={'id':1,'username':'synthetic'}
    service._user.return_value=user;service._session.return_value=session
    service._locked_record.return_value=(user,session,record)
    service._check_submission.side_effect=lambda cursor,row,actor:row
    return FormDispatch(service,transport='browser'),service,cur,session,record,user


@pytest.mark.parametrize('enabled',[False,True])
def test_transport_readiness_uses_explicit_local_configuration(monkeypatch,enabled):
    monkeypatch.setenv('GOOGLE_FORM_AUTO_TRANSPORT','browser')
    with patch('modules.browser_submission.BrowserFormClient') as browser:
        browser.return_value.available.return_value={'available':enabled}
        assert configured_transport()==('browser' if enabled else None)
        browser.return_value.submit.assert_not_called()
    monkeypatch.setenv('GOOGLE_FORM_AUTO_TRANSPORT','apps_script')
    with patch('modules.automatic_submission.AutoSubmissionSettings.from_env',return_value=SimpleNamespace(enabled=enabled)):
        assert configured_transport()==('apps_script' if enabled else None)
    monkeypatch.setenv('GOOGLE_FORM_AUTO_TRANSPORT','unrecognized')
    assert configured_transport() is None


def test_transport_factory_never_falls_back_to_unapproved_destination():
    with patch('modules.browser_submission.BrowserFormClient') as browser,patch('modules.automatic_submission.AutomaticFormClient') as script:
        assert client_for('browser') is browser.return_value
        assert client_for('apps_script') is script.return_value
    with pytest.raises(WorkflowError):client_for('unrecognized')


def test_legacy_enqueue_without_transport_does_not_prepare_or_allocate():
    dispatch,service,_,_,_,_=boundary();dispatch.transport=None
    with patch('modules.form_dispatch.configured_transport',return_value=None),pytest.raises(WorkflowError):dispatch.enqueue(3,1)
    service.prepare_submission.assert_not_called()


def test_concurrent_existing_attempt_is_reused_after_prepare():
    dispatch,service,_,_,_,_=boundary();existing={'id':'persisted','status':'QUEUED'}
    with patch.object(dispatch,'latest',return_value=None),patch.object(dispatch,'_active_job',return_value=existing),patch.object(dispatch,'_new_job') as create:
        assert dispatch.enqueue(3,1)==existing
    service.prepare_submission.assert_called_once_with(3,1);create.assert_not_called()


def test_opened_manual_form_is_not_automatically_replayed():
    dispatch,service,_,_,_,_=boundary(record={'google_form_status':'FORM_OPENED'})
    with patch.object(dispatch,'latest',return_value=None),patch.object(dispatch,'_active_job',return_value=None),patch.object(dispatch,'_new_job') as create,pytest.raises(WorkflowError):dispatch.enqueue(3,1)
    create.assert_not_called()


@pytest.mark.parametrize('session',[{'restore_review_required':1},{'status':'PAUSED'},{'workflow_stage':'CLOSED'},{'submission_mode':'PER_RECORD'}])
def test_box_enqueue_refuses_unreviewed_or_ineligible_session(session):
    dispatch,service,cur,_,_,_=boundary({'submission_mode':'BOX_BATCH','workflow_stage':'FINALIZED',**session})
    with pytest.raises(WorkflowError):dispatch.enqueue_box(2,1)
    service._update.assert_not_called();assert not cur.execute.called


def test_box_enqueue_requires_transport_before_persisting_jobs():
    dispatch,service,_,_,_,_=boundary();dispatch.transport=None
    with patch('modules.form_dispatch.configured_transport',return_value=None),pytest.raises(WorkflowError):dispatch.enqueue_box(2,1)
    service._update.assert_not_called()


@pytest.mark.parametrize('changes',[{'google_form_status':'DRAFT'},{'provisional_file_number':None},{'verification_status':'PERLU_DIPERIKSA'}])
def test_frozen_record_missing_validation_or_number_is_not_queued(changes):
    dispatch,service,cur,_,record,_=boundary({'submission_mode':'BOX_BATCH','workflow_stage':'FINALIZED'}, {'google_form_status':'BATCH_READY','verification_status':'TERVERIFIKASI',**changes})
    cur.fetchall.return_value=[record];cur.fetchone.return_value=None
    with patch.object(dispatch,'_active_job',return_value=None),patch.object(dispatch,'_new_job') as create,pytest.raises(WorkflowError):dispatch.enqueue_box(2,1)
    create.assert_not_called();service._audit.assert_not_called()


@pytest.mark.parametrize('changes',[{'restore_review_required':1},{'status':'PAUSED'},{'submission_mode':'BOX_BATCH','workflow_stage':'FINALIZED'}])
def test_worker_quarantines_candidate_that_is_not_authorized_to_send(changes):
    dispatch,service,cur,session,record,user=boundary(changes,{'google_form_status':'AUTO_QUEUED'})
    job={'id':'attempt','status':'QUEUED','record_id':3,'user_id':1,'payload_hash':'unchanged'}
    with patch.object(dispatch,'_job',return_value=job),patch.object(dispatch,'_system_record',return_value=(user,session,record)),patch.object(dispatch,'_new_job') as create:
        assert dispatch._claim_candidate(cur,job)['skipped']
    assert any("status='NOT_SENT'" in call.args[0] for call in cur.execute.call_args_list)
    create.assert_not_called()


def test_candidate_already_claimed_by_another_worker_is_not_sent():
    dispatch,service,cur,_,_,_=boundary()
    with patch.object(dispatch,'_job',return_value={'status':'RUNNING'}):assert dispatch._claim_candidate(cur,{'id':'attempt','record_id':3,'user_id':1}) is None
    service._update.assert_not_called();assert not cur.execute.called


def test_deleted_or_terminal_attempt_does_not_accept_late_evidence():
    dispatch,service,cur,_,_,_=boundary()
    for job in (None,{'id':'attempt','status':'NOT_SENT'}):
        with patch.object(dispatch,'_job',return_value=job):dispatch._record_result('attempt',SimpleNamespace(status='SUBMITTED'))
    assert not cur.execute.called;service._update.assert_not_called()


@pytest.mark.parametrize('job', [None, {'id':'attempt','status':'QUEUED','payload_hash':'unused'}])
def test_finalization_requires_a_persisted_accepted_receipt(job):
    dispatch,service,_,session,record,user=boundary()
    with patch.object(dispatch,'_job',return_value=job),patch.object(dispatch,'_system_record',return_value=(user,session,record)):
        if job is None:assert dispatch.finalize('attempt') is None
        else:
            with pytest.raises(WorkflowError):dispatch.finalize('attempt')
    service._update.assert_not_called()


def test_legacy_number_conflict_keeps_receipt_for_administrator():
    dispatch,service,_,session,record,user=boundary(record={'provisional_file_number':2})
    job={'id':'attempt','status':'SUBMITTED','payload_hash':snapshot_hash(record)}
    with patch.object(dispatch,'_job',return_value=job),patch.object(dispatch,'_system_record',return_value=(user,session,record)),pytest.raises(WorkflowError):dispatch.finalize('attempt')
    service._update.assert_not_called()


@pytest.mark.parametrize('job',[None,{'id':'attempt','status':'SUBMITTED'}])
def test_reconciliation_cannot_claim_an_accepted_response_was_not_sent(job):
    dispatch,service,cur,_,_,_=boundary(record={'google_form_status':'AUTO_UNCERTAIN'})
    cur.fetchone.return_value=job
    with pytest.raises(WorkflowError):dispatch.reconcile(3,1,'NOT_SENT','The officer checked the source response.')
    service._update.assert_not_called();service._audit.assert_not_called()


def test_output_failure_log_redacts_metadata_and_does_not_clobber_other_lease(caplog):
    dispatch,service,cur,_,_,_=boundary();cur.fetchone.return_value={'id':2}
    service.finish_box_outputs.side_effect=OSError('https://private.invalid/?company=Sensitive')
    assert dispatch._recover_outputs()
    service.finish_box_outputs.assert_called_once_with(2)
    assert 'OSError' in caplog.text and 'Sensitive' not in caplog.text
    assert all(not call.args[0].startswith('UPDATE') for call in cur.execute.call_args_list)


def test_missing_or_replaced_receipt_is_not_marked_as_failed():
    dispatch,_,cur,session,record,user=boundary()
    for job in (None,{'id':'attempt','status':'RUNNING'}):
        with patch.object(dispatch,'_job',return_value=job),patch.object(dispatch,'_system_record',return_value=(user,session,record)):dispatch._mark_finalization_failure('attempt')
    assert not cur.execute.called


def test_blocked_recovered_receipt_marks_box_for_reconciliation_without_network():
    dispatch,_,cur,session,record,user=boundary({'submission_mode':'BOX_BATCH'});cur.fetchone.return_value={'id':'attempt'}
    job={'id':'attempt','status':'SUBMITTED'}
    with patch.object(dispatch,'finalize',side_effect=WorkflowError('sequence conflict')),patch.object(dispatch,'_job',return_value=job),patch.object(dispatch,'_system_record',return_value=(user,session,record)):
        assert dispatch._recover_receipt() is False
    updates=[call.args[0] for call in cur.execute.call_args_list if call.args[0].startswith('UPDATE')]
    assert any('failure_reason=' in sql for sql in updates) and any("workflow_stage='RECONCILIATION'" in sql for sql in updates)


def test_skipped_claim_never_launches_transport():
    dispatch,_,_,_,_,_=boundary();client=Mock();dispatch.client_factory=client
    with patch.object(dispatch,'recover_expired'),patch.object(dispatch,'_recover_receipt',return_value=False),patch.object(dispatch,'_recover_outputs',return_value=False),patch.object(dispatch,'claim',return_value={'skipped':True}):assert dispatch.run_once()
    client.assert_not_called()


def test_numbering_failure_after_acceptance_does_not_replay_the_transport():
    dispatch,_,_,_,_,_=boundary();client=Mock();dispatch.client_factory=lambda _:client
    job={'id':'attempt','record_id':3,'record':{},'transport':'browser','payload_hash':'hash','user_id':1}
    with patch.object(dispatch,'recover_expired'),patch.object(dispatch,'_recover_receipt',return_value=False),patch.object(dispatch,'_recover_outputs',return_value=False),patch.object(dispatch,'claim',return_value=job),patch.object(dispatch,'_record_result'),patch.object(dispatch,'_job',return_value={'status':'SUBMITTED'}),patch.object(dispatch,'finalize',side_effect=WorkflowError('sequence conflict')),patch.object(dispatch,'_mark_finalization_failure') as mark,patch.object(dispatch,'_legacy_storage') as relocate:
        assert dispatch.run_once()
    assert client.submit.call_count==1;mark.assert_called_once_with('attempt');relocate.assert_not_called()


def test_legacy_relocation_updates_database_without_new_submission(tmp_path):
    dispatch,service,cur,_,_,_=boundary();cur.fetchone.return_value={'submission_mode':'PER_RECORD'}
    final={'id':3,'archive_session_id':2,'draft_id':'draft','nomor_boks':'00125','nomor_berkas':1}
    with patch('modules.storage_manager.finalize_draft_documents',return_value=tmp_path/'final'):
        dispatch._legacy_storage(final,1)
    service.update_storage.assert_called_once_with(3,1,str(tmp_path/'final'))


@pytest.fixture(scope='module')
def local_browser():
    if not Path('/usr/bin/chromium').is_file():pytest.skip('Local Chromium unavailable')
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,executable_path='/usr/bin/chromium')
        yield browser
        browser.close()


def rendered_questions(modifier):
    payload=dict(zip(LABELS,('Synthetic Officer','PT SYNTHETIC','Jl. Test','2015','BAIK','1','00125','1')))
    questions=[]
    for index,(label,value) in enumerate(payload.items()):
        escaped=html.escape(value,quote=True);heading=f'<div role="heading">{html.escape(label)} *</div>'
        if index==0:
            control=f'<div role="listbox"><div role="option" aria-selected="true" data-value="{escaped}">{escaped}</div></div>'
            if modifier=='missing_data_value':control=control.replace(f' data-value="{escaped}"','')
            if modifier=='two_selected':control=control.replace('</div></div>','</div><div role="option" aria-selected="true">Other</div></div>')
            if modifier=='wrong_data_value':control=control.replace(f'data-value="{escaped}"','data-value="Wrong"')
            if modifier=='bad_heading':heading=''
            if modifier=='unknown_label':heading='<div role="heading">Unexpected field *</div>'
            if modifier=='unsupported_control':control='<select><option>Unsupported</option></select>'
        elif label in ('TINGKAT PERKEMBANGAN','JUMLAH'):
            control=f'<div role="radiogroup"><div role="radio" aria-label="{escaped}" aria-checked="true" data-value="{escaped}"></div></div>'
            if modifier=='two_checked' and label=='JUMLAH':control=control.replace('</div></div>','</div><div role="radio" aria-label="Other" aria-checked="true"></div></div>')
        else:control=f'<input type="text" value="{escaped}">'
        questions.append(f'<div role="listitem">{heading}{control}</div>')
    extra='<input aria-invalid="true">' if modifier=='invalid_required' else ''
    return '<html><body>'+''.join(questions)+extra+'</body></html>',payload


@pytest.mark.parametrize('problem',['bad_heading','unknown_label','unsupported_control','two_selected','wrong_data_value','two_checked','invalid_required'])
def test_browser_readback_rejects_ambiguous_or_changed_controls_before_click(local_browser,problem):
    page=local_browser.new_page()
    try:
        document,payload=rendered_questions(problem);page.set_content(document)
        with pytest.raises(_BeforeClickError):BrowserFormClient._readback(page,payload)
    finally:page.close()


def test_browser_dropdown_without_data_attribute_uses_visible_value(local_browser):
    page=local_browser.new_page()
    try:
        document,payload=rendered_questions('missing_data_value');page.set_content(document)
        BrowserFormClient._readback(page,payload)
    finally:page.close()


def test_browser_availability_import_failure_is_safe():
    with patch('modules.browser_submission.importlib.util.find_spec',side_effect=ModuleNotFoundError):
        assert BrowserFormClient().available()['available'] is False


def test_confirmation_still_requiring_a_submit_button_is_not_success():
    page=Mock();page.url='https://docs.google.com/forms/d/e/synthetic/formResponse'
    page.locator.return_value.count.return_value=0
    def role(role_name,**kwargs):return SimpleNamespace(count=lambda: 1 if role_name=='button' else 0)
    page.get_by_role.side_effect=role
    assert not BrowserFormClient._confirmed(page,'https://docs.google.com/forms/d/e/synthetic/viewform')


@pytest.mark.parametrize('problem', ['wrong_key', 'wrong_hash', 'script_missing_remote_id'])
def test_mismatched_accepted_evidence_is_quarantined_instead_of_numbered(problem):
    dispatch, service, cur, _, _, _ = boundary()
    job = {'id': 'saved-key', 'status': 'RUNNING', 'payload_hash': 'saved-hash',
           'transport': 'apps_script' if problem == 'script_missing_remote_id' else 'browser'}
    receipt = SimpleNamespace(status='SUBMITTED', idempotency_key='other-key' if problem == 'wrong_key' else job['id'],
                              payload_hash='other-hash' if problem == 'wrong_hash' else job['payload_hash'],
                              remote_response_id=None, attempted=True)
    with patch.object(dispatch, '_job', return_value=job), patch.object(dispatch, '_apply_failure') as quarantine:
        dispatch._record_result(job['id'], receipt)
    assert cur.execute.call_args.args[1][0] == 'UNCERTAIN'
    quarantine.assert_called_once_with(job['id'], 'UNCERTAIN')
    service._update.assert_not_called()


@pytest.mark.parametrize('row_status,job_status', [('SUBMISSION_CONFIRMED', 'UNCERTAIN'), ('AUTO_UNCERTAIN', 'SUBMITTED')])
def test_late_failure_cannot_overwrite_a_confirmed_record_or_replaced_attempt(row_status, job_status):
    dispatch, service, cur, session, record, user = boundary(record={'google_form_status': row_status})
    job = {'id': 'attempt', 'status': job_status}
    with patch.object(dispatch, '_job', return_value=job), patch.object(dispatch, '_system_record', return_value=(user, session, record)):
        dispatch._apply_failure('attempt', 'UNCERTAIN')
    service._update.assert_not_called(); service._audit.assert_not_called()
    assert not cur.execute.called


def test_failure_for_deleted_attempt_does_not_touch_archive_record():
    dispatch, service, cur, *_ = boundary()
    with patch.object(dispatch, '_job', return_value=None): dispatch._apply_failure('missing', 'UNCERTAIN')
    service._update.assert_not_called(); assert not cur.execute.called


def test_box_enqueue_does_not_infer_not_sent_from_unrecognized_prior_status():
    dispatch, service, cur, *_ = boundary({'submission_mode': 'BOX_BATCH', 'workflow_stage': 'FINALIZED'})
    cur.fetchall.return_value = [{'id': 3, 'google_form_status': 'BATCH_READY'}]
    cur.fetchone.return_value = {'status': 'UNKNOWN'}
    with patch.object(dispatch, '_active_job', return_value=None), patch.object(dispatch, '_new_job') as create, pytest.raises(WorkflowError):
        dispatch.enqueue_box(2, 1)
    create.assert_not_called(); service._update.assert_not_called()


@pytest.mark.parametrize('problem', ['inactive_officer', 'changed_payload', 'changed_record_status'])
def test_worker_rechecks_officer_and_exact_payload_before_any_send(problem):
    dispatch, service, cur, session, record, user = boundary(record={'google_form_status': 'VERIFIED' if problem == 'changed_record_status' else 'AUTO_QUEUED'})
    job = {'id': 'attempt', 'record_id': 3, 'user_id': 1, 'status': 'QUEUED', 'payload_hash': 'saved-hash'}
    if problem == 'inactive_officer': service._locked_record.side_effect = WorkflowError('Akun tidak aktif')
    with patch.object(dispatch, '_job', return_value=job), patch.object(dispatch, '_system_record', return_value=(user, session, record)), patch('modules.form_dispatch.canonical_payload', return_value=({}, 'changed-hash' if problem == 'changed_payload' else 'saved-hash')):
        assert dispatch._claim_candidate(cur, job)['skipped']
    service._update.assert_not_called()
    assert not any("status='RUNNING'" in call.args[0] for call in cur.execute.call_args_list)
    assert any("status='NOT_SENT'" in call.args[0] for call in cur.execute.call_args_list)


def test_confirmed_legacy_receipt_is_idempotent_without_advancing_sequence():
    dispatch, service, cur, session, record, user = boundary(record={'google_form_status': 'SUBMISSION_CONFIRMED', 'nomor_berkas': 1})
    job = {'id': 'attempt', 'status': 'SUBMITTED', 'payload_hash': snapshot_hash(record)}
    with patch.object(dispatch, '_job', return_value=job), patch.object(dispatch, '_system_record', return_value=(user, session, record)):
        assert dispatch.finalize('attempt') == record
    service._update.assert_not_called(); assert not cur.execute.called


@pytest.mark.parametrize('problem', ['success', 'no_confirmation', 'click_timeout', 'goto_failure', 'redirect', 'missing_button', 'readback_changed', 'launch_failure'])
def test_browser_lifecycle_closes_and_releases_slot_without_replaying(problem, caplog):
    """Mock only the browser boundary; use the real attempt/uncertainty lifecycle."""
    from contextlib import ExitStack
    from unittest.mock import MagicMock
    import uuid
    from modules.browser_submission import BrowserSubmissionSettings
    client = BrowserFormClient(BrowserSubmissionSettings(enabled=True))
    page = Mock(); button = page.get_by_role.return_value
    button.count.return_value = 0 if problem == 'missing_button' else 1
    button.is_visible.return_value = True; button.is_enabled.return_value = True
    if problem == 'click_timeout': button.click.side_effect = TimeoutError('private prefilled URL must not be logged')
    if problem == 'goto_failure': page.goto.side_effect = OSError('private prefilled URL must not be logged')
    browser = Mock(); browser.new_context.return_value.new_page.return_value = page
    playwright = Mock(); playwright.chromium.launch.return_value = browser
    if problem == 'launch_failure': playwright.chromium.launch.side_effect = OSError('local launch failed')
    context = MagicMock(); context.__enter__.return_value = playwright
    record = {'verification_status': 'TERVERIFIKASI', 'google_form_status': 'AUTO_SUBMITTING'}
    synthetic_url = 'https://example.invalid/forms/d/e/synthetic/viewform'
    with ExitStack() as stack:
        stack.enter_context(patch('modules.browser_submission.canonical_payload', return_value=({'Petugas': 'Synthetic'}, 'hash')))
        stack.enter_context(patch('modules.browser_submission.build_prefilled_url', return_value=synthetic_url))
        stack.enter_context(patch('modules.browser_submission.form_mapping', return_value={'url': synthetic_url}))
        stack.enter_context(patch.object(client, 'available', return_value={'available': True}))
        stack.enter_context(patch.object(client, '_browser_path', return_value='/synthetic/chromium'))
        stack.enter_context(patch.object(client, '_check_destination', return_value=problem != 'redirect'))
        stack.enter_context(patch.object(client, '_readback', side_effect=_BeforeClickError('synthetic changed field') if problem == 'readback_changed' else None))
        stack.enter_context(patch.object(client, '_confirmed', return_value=problem == 'success'))
        slot = stack.enter_context(patch('modules.browser_submission._BROWSER_SLOT'))
        slot.acquire.return_value = True
        stack.enter_context(patch('playwright.sync_api.sync_playwright', return_value=context))
        result = client.submit(record, str(uuid.uuid4()))
    after_click = problem in ('success', 'no_confirmation', 'click_timeout')
    assert result.status == ('SUBMITTED' if problem == 'success' else 'UNCERTAIN' if after_click else 'NOT_SENT')
    assert result.attempted == after_click
    assert button.click.call_count == (1 if after_click else 0)
    assert playwright.chromium.launch.call_args.kwargs.get('chromium_sandbox') is True
    assert browser.close.call_count == (0 if problem == 'launch_failure' else 1)
    slot.release.assert_called_once()
    assert 'private prefilled URL' not in caplog.text


def test_global_dispatch_lock_prevents_two_browser_workers_from_running_together():
    dispatch, service, cursor, *_ = boundary()
    cursor.fetchone.side_effect = [{'id': 1}, {'id': 'already-running'}]
    with patch.object(dispatch, '_claim_candidate') as claim:
        assert dispatch.claim() is None
    claim.assert_not_called(); service._update.assert_not_called()
    assert len(cursor.execute.call_args_list) == 2


def test_browser_unavailable_returns_not_sent_before_acquiring_any_slot():
    import uuid
    from modules.browser_submission import BrowserSubmissionSettings
    client = BrowserFormClient(BrowserSubmissionSettings(enabled=True))
    record = {'verification_status': 'TERVERIFIKASI', 'google_form_status': 'AUTO_SUBMITTING'}
    url = 'https://example.invalid/synthetic/viewform'
    with patch('modules.browser_submission.canonical_payload', return_value=({}, 'hash')), patch('modules.browser_submission.build_prefilled_url', return_value=url), patch('modules.browser_submission.form_mapping', return_value={'url': url}), patch.object(client, 'available', return_value={'available': False}), patch('modules.browser_submission._BROWSER_SLOT') as slot:
        result = client.submit(record, str(uuid.uuid4()))
    assert result.status == 'NOT_SENT' and not result.attempted
    slot.acquire.assert_not_called(); slot.release.assert_not_called()


def test_confirmation_from_a_different_destination_is_never_accepted():
    page = Mock(); page.url = 'https://other.invalid/synthetic/formResponse'
    assert not BrowserFormClient._confirmed(page, 'https://example.invalid/synthetic/viewform')
    page.get_by_role.assert_not_called()
