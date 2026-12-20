import os
import uuid
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from modules.form_dispatch import FormDispatch
from modules import db_manager as db
from modules.archive_session_manager import ArchiveService
from modules.automatic_submission import canonical_payload

pytestmark=pytest.mark.skipif(os.getenv('ARSIP_MYSQL_TEST')!='1',reason='Dedicated MySQL required')

@pytest.fixture
def prepared():
    assert db.MYSQL_DATABASE=='arsip_test' and db.MYSQL_PORT==13306
    name='dispatch_'+uuid.uuid4().hex[:12]
    with db.get_connection() as c,c.cursor() as q:
        q.execute("INSERT INTO users(username,full_name,password_hash,google_form_officer) VALUES(%s,'Petugas Test','unused','Petugas Test')",(name,));uid=q.lastrowid;c.commit()
    service=ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None);session=service.start_session(uid,str(int(uuid.uuid4().hex[:8],16)),'2015')
    # Explicit compatibility fixture; new application sessions use BOX_BATCH.
    with db.get_connection() as c,c.cursor() as q:
        q.execute("UPDATE archive_sessions SET submission_mode='PER_RECORD' WHERE id=%s",(session['id'],));c.commit()
    row=service.create_draft(session['id'],uid,str(uuid.uuid4()))
    row=service.verify_record(row['id'],uid,'PT TEST','Jl. Raya Test No. 1','2015','BAIK')
    with patch('modules.google_form_handler.officer_choices',return_value=('Petugas Test',)):
        try:yield service,session,row,uid
        finally:
            with db.get_connection() as c,c.cursor() as q:
                for table in ('arsip_siup','audit_logs'):q.execute(f'DELETE FROM {table} WHERE user_id=%s',(uid,))
                q.execute('DELETE FROM archive_sessions WHERE assigned_user_id=%s',(uid,));q.execute('DELETE FROM users WHERE id=%s',(uid,));c.commit()


def test_confirmed_browser_receipt_finalizes_once(prepared):
    service,session,row,uid=prepared
    class Client:
        calls=0
        def submit(self,record,key):
            self.calls+=1
            return SimpleNamespace(status='SUBMITTED',idempotency_key=key,payload_hash=canonical_payload(record)[1],remote_response_id=None,attempted=True,message='')
    client=Client();dispatch=FormDispatch(service,client_factory=lambda transport:client,transport='browser')
    a=dispatch.enqueue(row['id'],uid);assert dispatch.enqueue(row['id'],uid)['id']==a['id']
    assert service.session(session['id'],uid)['next_file_number']==1
    assert dispatch.run_once()
    final=service.records(session['id'],uid)[0]
    assert final['google_form_status']=='SUBMISSION_CONFIRMED' and final['confirmation_method']=='BROWSER_CONFIRMED'
    assert final['remote_response_id'] is None and final['nomor_berkas']==1
    dispatch.finalize(a['id']);assert service.session(session['id'],uid)['next_file_number']==2
    assert not dispatch.run_once() and client.calls==1


def test_uncertain_is_never_replayed(prepared):
    service,session,row,uid=prepared
    class Client:
        calls=0
        def submit(self,record,key):
            self.calls+=1;raise TimeoutError('private transport detail')
    client=Client();dispatch=FormDispatch(service,client_factory=lambda _:client,transport='browser')
    job=dispatch.enqueue(row['id'],uid);dispatch.run_once()
    assert dispatch.latest(row['id'],uid)['status']=='UNCERTAIN'
    assert not dispatch.run_once() and client.calls==1
    assert service.session(session['id'],uid)['next_file_number']==1
    with pytest.raises(ValueError):service.prepare_submission(row['id'],uid)
    assert job['id']


def test_expired_running_job_is_uncertain_not_queued(prepared):
    service,session,row,uid=prepared
    dispatch=FormDispatch(service,client_factory=lambda _:None,transport='browser')
    dispatch.enqueue(row['id'],uid);job=dispatch.claim()
    with db.get_connection() as c,c.cursor() as q:
        q.execute('UPDATE form_submission_jobs SET lease_expires_at=DATE_SUB(NOW(),INTERVAL 1 SECOND) WHERE id=%s',(job['id'],));c.commit()
    dispatch.recover_expired()
    assert dispatch.latest(row['id'],uid)['status']=='UNCERTAIN'
    assert dispatch.claim() is None
    assert service.session(session['id'],uid)['next_file_number']==1


def reply(job,status='SUBMITTED',attempted=True,key=None,hash_value=None,remote=None):
    return SimpleNamespace(status=status,idempotency_key=key or job['id'],payload_hash=hash_value or job['payload_hash'],remote_response_id=remote,attempted=attempted,message='')


def test_crash_after_receipt_recovers_without_resubmitting(prepared):
    service,session,row,uid=prepared
    dispatch=FormDispatch(service,transport='browser')
    dispatch.enqueue(row['id'],uid);job=dispatch.claim();dispatch._record_result(job['id'],reply(job))
    def no_network(_):raise AssertionError('Replayed external submission')
    recovered=FormDispatch(service,transport='browser',client_factory=no_network)
    assert recovered.run_once()
    assert service.session(session['id'],uid)['next_file_number']==2


def test_receipt_survives_mapping_removal_and_account_deactivation(prepared):
    service,session,row,uid=prepared
    dispatch=FormDispatch(service,transport='browser');dispatch.enqueue(row['id'],uid);job=dispatch.claim()
    dispatch._record_result(job['id'],reply(job))
    with db.get_connection() as c,c.cursor() as q:
        q.execute('UPDATE users SET is_active=0,google_form_officer=NULL WHERE id=%s',(uid,));c.commit()
    with patch('modules.google_form_handler.officer_choices',return_value=()):
        assert dispatch.finalize(job['id'])['nomor_berkas']==1


def test_mismatched_receipt_never_advances_number(prepared):
    service,session,row,uid=prepared
    dispatch=FormDispatch(service,transport='browser');dispatch.enqueue(row['id'],uid);job=dispatch.claim()
    dispatch._record_result(job['id'],reply(job,key=str(uuid.uuid4())))
    assert dispatch.latest(row['id'],uid)['status']=='UNCERTAIN'
    assert service.session(session['id'],uid)['next_file_number']==1


def test_before_click_failure_can_be_explicitly_reconciled_and_retried(prepared):
    service,session,row,uid=prepared
    dispatch=FormDispatch(service,transport='browser');dispatch.enqueue(row['id'],uid);job=dispatch.claim()
    dispatch._record_result(job['id'],reply(job,'NOT_SENT',False))
    assert dispatch.latest(row['id'],uid)['status']=='NOT_SENT'
    dispatch.reconcile(row['id'],uid,'NOT_SENT','Browser belum menekan Kirim; field wajib tidak sesuai.')
    retry=dispatch.enqueue(row['id'],uid)
    assert retry['id']!=job['id'] and dispatch.latest(row['id'],uid)['id']==retry['id']
    assert service.session(session['id'],uid)['next_file_number']==1


def test_uncertainty_requires_explicit_officer_confirmation(prepared):
    service,session,row,uid=prepared
    dispatch=FormDispatch(service,transport='browser');dispatch.enqueue(row['id'],uid);job=dispatch.claim()
    dispatch._record_result(job['id'],reply(job,'UNCERTAIN'))
    with pytest.raises(ValueError):dispatch.reconcile(row['id'],uid,'CONFIRMED','')
    final=dispatch.reconcile(row['id'],uid,'CONFIRMED','Petugas telah memeriksa bukti penerimaan secara manual.')
    assert final['confirmation_method']=='OFFICER_CONFIRMED' and final['nomor_berkas']==1


def test_invalid_head_does_not_block_another_officer(prepared):
    service,session,row,uid=prepared
    dispatch=FormDispatch(service,transport='browser');first=dispatch.enqueue(row['id'],uid)
    with db.get_connection() as c,c.cursor() as q:
        q.execute("INSERT INTO users(username,full_name,password_hash,google_form_officer) VALUES(%s,'Petugas Test','unused','Petugas Test')",('follower_'+uuid.uuid4().hex[:12],));other=q.lastrowid;c.commit()
    try:
        other_session=service.start_session(other,str(int(uuid.uuid4().hex[:8],16)),'2015')
        with db.get_connection() as c,c.cursor() as q:
            q.execute("UPDATE archive_sessions SET submission_mode='PER_RECORD' WHERE id=%s",(other_session['id'],));c.commit()
        other_row=service.create_draft(other_session['id'],other,str(uuid.uuid4()))
        service.verify_record(other_row['id'],other,'PT OTHER','Jl. Test','2015','BAIK')
        second=dispatch.enqueue(other_row['id'],other)
        with db.get_connection() as c,c.cursor() as q:
            q.execute('UPDATE form_submission_jobs SET created_at=DATE_SUB(NOW(),INTERVAL 1 DAY) WHERE id=%s',(first['id'],))
            q.execute('UPDATE users SET is_active=0 WHERE id=%s',(uid,));c.commit()
        assert dispatch.claim()['skipped']
        assert dispatch.claim()['id']==second['id']
    finally:
        with db.get_connection() as c,c.cursor() as q:
            for table in ('arsip_siup','audit_logs'):q.execute(f'DELETE FROM {table} WHERE user_id=%s',(other,))
            q.execute('DELETE FROM archive_sessions WHERE assigned_user_id=%s',(other,));q.execute('DELETE FROM users WHERE id=%s',(other,));c.commit()


def test_blocked_local_finalization_keeps_proof_without_poisoning_queue(prepared):
    service,_,row,uid=prepared
    dispatch=FormDispatch(service,transport='browser');dispatch.enqueue(row['id'],uid);job=dispatch.claim()
    dispatch._record_result(job['id'],reply(job))
    with db.get_connection() as c,c.cursor() as q:
        q.execute('UPDATE arsip_siup SET provisional_file_number=99 WHERE id=%s',(row['id'],));c.commit()
    assert not dispatch.run_once()
    stored=dispatch.latest(row['id'],uid)
    assert stored['status']=='SUBMITTED' and stored['failure_reason']
    assert not dispatch.run_once()
