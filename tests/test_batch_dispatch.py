"""Box batch integration; no production forms and only disposable SQL fixtures."""
from contextlib import contextmanager
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch
import uuid

import pytest
from modules.archive_numbering import WorkflowError
from modules.archive_session_manager import ArchiveService
from modules.form_dispatch import FormDispatch


def test_single_record_entrypoint_cannot_bypass_box_finalization():
    service=Mock(spec=ArchiveService)
    @contextmanager
    def transaction(): yield Mock()
    service._transaction=transaction
    service._locked_record.return_value=({'id':1},{'id':2,'submission_mode':'BOX_BATCH','workflow_stage':'COLLECTING'},{'id':3})
    dispatch=FormDispatch(service,transport='browser')
    with patch.object(dispatch,'latest',return_value=None),pytest.raises(WorkflowError,match='boks|batch'):
        dispatch.enqueue(3,1)
    service.prepare_submission.assert_not_called()


def test_batch_api_is_available():
    assert callable(getattr(FormDispatch,'enqueue_box',None))
    assert callable(getattr(FormDispatch,'retry_box',None))


MYSQL=pytest.mark.skipif(os.getenv('ARSIP_MYSQL_TEST')!='1',reason='Dedicated disposable MySQL required')


@pytest.fixture
def box_factory():
    from modules import db_manager as db
    assert db.MYSQL_DATABASE=='arsip_test' and db.MYSQL_PORT==13306
    users=[]
    service=ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None)
    def make(count=3):
        with db.get_connection() as conn,conn.cursor() as cur:
            cur.execute("INSERT INTO users(username,full_name,password_hash,google_form_officer) VALUES(%s,'Petugas Batch','unused','Petugas Batch')",('batch_dispatch_'+uuid.uuid4().hex[:12],))
            user_id=cur.lastrowid;users.append(user_id);conn.commit()
        session=service.start_session(user_id,str(int(uuid.uuid4().hex[:12],16)),'2015',75)
        records=[]
        for index in range(count):
            record=service.create_draft(session['id'],user_id,str(uuid.uuid4()))
            records.append(service.verify_record(record['id'],user_id,f'PT TEST {index}','Jl. Test No. 1','2016' if index==1 else '2015','BAIK'))
        return service,session,records,user_id
    with patch('modules.google_form_handler.officer_choices',return_value=('Petugas Batch',)):
        try: yield make
        finally:
            with db.get_connection() as conn,conn.cursor() as cur:
                for user_id in users:
                    for table in ('arsip_siup','audit_logs'):cur.execute(f'DELETE FROM {table} WHERE user_id=%s',(user_id,))
                    cur.execute('DELETE FROM archive_sessions WHERE assigned_user_id=%s',(user_id,))
                    cur.execute('DELETE FROM users WHERE id=%s',(user_id,))
                conn.commit()


def submitted(job):
    return SimpleNamespace(status='SUBMITTED',idempotency_key=job['id'],payload_hash=job['payload_hash'],remote_response_id=None,attempted=True)


@MYSQL
def test_verified_records_do_not_send_before_finalization_and_start(box_factory):
    service,session,rows,uid=box_factory()
    dispatch=FormDispatch(service,transport='browser')
    with pytest.raises(WorkflowError):dispatch.enqueue_box(session['id'],uid)
    with pytest.raises(WorkflowError):service.prepare_submission(rows[0]['id'],uid)
    assert dispatch.claim() is None
    service.finalize_box_data(session['id'],uid,True)
    assert dispatch.claim() is None
    first=dispatch.enqueue_box(session['id'],uid)
    again=dispatch.enqueue_box(session['id'],uid)
    assert len(first)==len(again)==3
    assert {job['id'] for job in first}=={job['id'] for job in again}
    assert service.session(session['id'],uid)['next_file_number']==1


@MYSQL
def test_confirmations_defer_all_official_numbers_until_entire_box_received(box_factory):
    service,session,rows,uid=box_factory()
    dispatch=FormDispatch(service,transport='browser')
    service.finalize_box_data(session['id'],uid,True);dispatch.enqueue_box(session['id'],uid)
    for index in range(3):
        job=dispatch.claim();assert job['record']['id']==rows[index]['id']
        dispatch._record_result(job['id'],submitted(job));dispatch.finalize(job['id'])
        saved=service.records(session['id'],uid)
        if index<2:
            assert all(row['nomor_berkas'] is None for row in saved)
            assert service.session(session['id'],uid)['next_file_number']==1
    assert [row['nomor_berkas'] for row in service.records(session['id'],uid)]==[1,2,3]
    assert service.session(session['id'],uid)['next_file_number']==4
    assert service.session(session['id'],uid)['workflow_stage']=='FINALIZING'


@MYSQL
def test_uncertain_head_blocks_its_box_but_another_box_can_progress(box_factory):
    a,session,rows,uid=box_factory(2)
    b,other,other_rows,other_uid=box_factory(1)
    dispatch=FormDispatch(a,transport='browser')
    a.finalize_box_data(session['id'],uid,True);dispatch.enqueue_box(session['id'],uid)
    first=dispatch.claim();dispatch._record_result(first['id'],SimpleNamespace(status='UNCERTAIN',idempotency_key=first['id'],payload_hash=first['payload_hash'],attempted=True))
    assert dispatch.claim() is None
    b.finalize_box_data(other['id'],other_uid,True);dispatch.enqueue_box(other['id'],other_uid)
    next_job=dispatch.claim();assert next_job['record']['id']==other_rows[0]['id']
    dispatch._record_result(next_job['id'],submitted(next_job));dispatch.finalize(next_job['id'])
    assert dispatch.claim() is None
    assert a.records(session['id'],uid)[1]['google_form_status']=='AUTO_QUEUED'


@MYSQL
def test_not_sent_reconciliation_keeps_frozen_number_and_requires_explicit_retry(box_factory):
    service,session,rows,uid=box_factory(2)
    dispatch=FormDispatch(service,transport='browser')
    service.finalize_box_data(session['id'],uid,True);dispatch.enqueue_box(session['id'],uid)
    job=dispatch.claim();dispatch._record_result(job['id'],SimpleNamespace(status='UNCERTAIN',idempotency_key=job['id'],payload_hash=job['payload_hash'],attempted=True))
    # Unknown attempts are not retried merely by pressing start/retry again.
    dispatch.retry_box(session['id'],uid);assert dispatch.claim() is None
    dispatch.reconcile(rows[0]['id'],uid,'NOT_SENT','Petugas sudah memastikan respons belum masuk.')
    row=service.records(session['id'],uid)[0]
    assert row['provisional_file_number']==1 and row['google_form_status']=='BATCH_READY'
    assert dispatch.claim() is None
    dispatch.retry_box(session['id'],uid)
    retry=dispatch.claim();assert retry['record']['id']==row['id'] and retry['id']!=job['id']
    assert retry['record']['provisional_file_number']==1


@MYSQL
def test_receipt_crash_recovery_does_not_replay_network_and_numbers_wait_for_rest(box_factory):
    service,session,rows,uid=box_factory(2)
    dispatch=FormDispatch(service,transport='browser')
    service.finalize_box_data(session['id'],uid,True);dispatch.enqueue_box(session['id'],uid)
    job=dispatch.claim();dispatch._record_result(job['id'],submitted(job))
    recovered=FormDispatch(service,transport='browser',client_factory=lambda _: (_ for _ in ()).throw(AssertionError('Network replay')))
    assert recovered.run_once()
    assert service.records(session['id'],uid)[0]['google_form_status']=='SUBMISSION_CONFIRMED'
    assert all(row['nomor_berkas'] is None for row in service.records(session['id'],uid))


@MYSQL
def test_round_robin_heads_avoid_one_box_monopolizing_browser(box_factory):
    service,a,arows,uid=box_factory(2)
    _,b,brows,other=box_factory(2)
    dispatch=FormDispatch(service,transport='browser')
    for session,owner in ((a,uid),(b,other)):
        service.finalize_box_data(session['id'],owner,True);dispatch.enqueue_box(session['id'],owner)
    first=dispatch.claim();dispatch._record_result(first['id'],submitted(first));dispatch.finalize(first['id'])
    second=dispatch.claim()
    assert second['record']['archive_session_id']!=first['record']['archive_session_id']


@pytest.mark.parametrize('method,args',[
    ('prepare_submission',()),('mark_form_opened',()),('fail_submission',('kendala',)),
    ('confirm_submission',()),('reset_submission',(True,'Sudah diperiksa petugas')),
])
def test_legacy_submission_mutations_cannot_operate_on_box_batches(method,args):
    from modules.submission_manager import SubmissionMixin
    class Service(SubmissionMixin):
        @contextmanager
        def _transaction(self): yield Mock()
        def _locked_record(self,*args,**kwargs):
            return {'id':1},{'submission_mode':'BOX_BATCH','workflow_stage':'COLLECTING'},{'id':3,'google_form_status':'VERIFIED'}
    with pytest.raises(WorkflowError,match='boks|batch'):
        getattr(Service(),method)(3,1,*args)


@MYSQL
def test_repeated_start_cannot_requeue_an_explicitly_reconciled_attempt(box_factory):
    service,session,rows,uid=box_factory(1)
    dispatch=FormDispatch(service,transport='browser')
    service.finalize_box_data(session['id'],uid,True);dispatch.enqueue_box(session['id'],uid)
    job=dispatch.claim()
    dispatch._record_result(job['id'],SimpleNamespace(status='UNCERTAIN',idempotency_key=job['id'],payload_hash=job['payload_hash'],attempted=True))
    dispatch.reconcile(rows[0]['id'],uid,'NOT_SENT','Petugas memastikan respons belum masuk ke form.')
    repeated=dispatch.enqueue_box(session['id'],uid)
    assert repeated[0]['id']==job['id'] and repeated[0]['status']=='NOT_SENT'
    assert dispatch.claim() is None
    retry=dispatch.retry_box(session['id'],uid)
    assert retry[0]['id']!=job['id']


def test_mismatched_not_sent_result_cannot_authorize_retry():
    service=Mock(spec=ArchiveService)
    @contextmanager
    def transaction(): yield cursor
    service._transaction=transaction
    cursor=Mock()
    cursor.fetchone.return_value={'id':'saved-key','status':'RUNNING','transport':'browser','payload_hash':'saved-hash'}
    dispatch=FormDispatch(service,transport='browser')
    with patch.object(dispatch,'_apply_failure') as failure:
        dispatch._record_result('saved-key',SimpleNamespace(status='NOT_SENT',idempotency_key='different-key',payload_hash='saved-hash',attempted=False))
    assert failure.call_args.args==('saved-key','UNCERTAIN')
