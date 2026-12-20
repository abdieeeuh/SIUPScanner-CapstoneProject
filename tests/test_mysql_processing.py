"""Real fair queue/backpressure/lease tests against a disposable MySQL DB."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import threading
import uuid

import pytest

from migrations.processing import migrate_processing
from modules import db_manager as db
from modules.archive_session_manager import ArchiveService
from modules.processing_queue import ProcessingQueue, QueueError
from modules.processing_worker import ProcessingWorker

pytestmark = pytest.mark.skipif(os.getenv('ARSIP_MYSQL_TEST') != '1', reason='Dedicated MySQL integration disabled')

@pytest.fixture
def fixture():
    assert db.MYSQL_DATABASE.endswith('_test') and db.MYSQL_PORT == 13306
    prefix='pq_'+uuid.uuid4().hex[:12]
    with db.get_connection() as conn, conn.cursor() as cur:
        migrate_processing(cur)
        users=[]
        for i in range(3):
            cur.execute("INSERT INTO users(username,full_name,password_hash,google_form_officer) VALUES(%s,%s,'unused','Test Officer')", (prefix+str(i),'Test '+str(i)))
            users.append(cur.lastrowid)
        conn.commit()
    service=ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None)
    records=[]
    for i,user in enumerate(users):
        session=service.start_session(user,prefix+str(i),'2015')
        records.append([service.create_draft(session['id'],user,str(uuid.uuid4())) for _ in range(3)])
    try:yield users,records,service
    finally:
        with db.get_connection() as conn, conn.cursor() as cur:
            markers=','.join(['%s']*len(users))
            for table,column in (('processing_jobs','user_id'),('processing_users','user_id'),('audit_logs','user_id'),('arsip_siup','user_id'),('archive_sessions','assigned_user_id'),('users','id')):
                cur.execute(f'DELETE FROM `{table}` WHERE `{column}` IN ({markers})',tuple(users))
            conn.commit()


def test_duplicate_clicks_enqueue_once(fixture):
    users,records,_=fixture
    queue=ProcessingQueue()
    barrier=threading.Barrier(10)
    def enqueue(_):
        barrier.wait()
        return queue.enqueue(records[0][0]['id'],users[0])
    with ThreadPoolExecutor(max_workers=10) as pool: jobs=list(pool.map(enqueue,range(10)))
    assert len({job['id'] for job in jobs})==1
    assert jobs[0]['status']=='QUEUED'
    assert jobs[0]['mode']=='ocr'


@pytest.mark.parametrize('state', ['QUEUED', 'RUNNING'])
def test_legacy_pending_job_uses_ocr_and_completed_history_is_preserved(fixture, state):
    users,records,_=fixture;queue=ProcessingQueue()
    completed=queue.enqueue(records[0][0]['id'],users[0]);finished=queue.claim('history-worker')
    queue.finish(finished['id'],finished['lease_token'],{'uraian_informasi':'PT HISTORI','alamat':'Jl. Histori'}, {'method':'ocr_gemma'})
    pending=queue.enqueue(records[0][1]['id'],users[0])
    with db.get_connection() as c,c.cursor() as q:
        q.execute("UPDATE processing_jobs SET mode='vision' WHERE id=%s",(completed['id'],))
        q.execute("UPDATE processing_jobs SET mode='vision',status=%s,attempts=1,lease_expires_at=DATE_SUB(NOW(),INTERVAL 1 SECOND) WHERE id=%s",(state,pending['id']))
        c.commit()
    claimed=queue.claim('ocr-worker')
    assert claimed['id']==pending['id'] and claimed['mode']=='ocr'
    with db.get_connection() as c,c.cursor() as q:
        q.execute('SELECT status,mode FROM processing_jobs WHERE id=%s',(completed['id'],))
        assert q.fetchone()=={'status':'SUCCEEDED','mode':'vision'}


def test_global_and_per_user_backpressure(fixture):
    users,records,_=fixture
    queue=ProcessingQueue(max_pending=3,max_per_user=2)
    queue.enqueue(records[0][0]['id'],users[0]);queue.enqueue(records[0][1]['id'],users[0])
    with pytest.raises(QueueError,match='akun'):queue.enqueue(records[0][2]['id'],users[0])
    queue.enqueue(records[1][0]['id'],users[1])
    with pytest.raises(QueueError,match='penuh'):queue.enqueue(records[2][0]['id'],users[2])


def test_fairness_global_worker_bound_and_leases(fixture):
    users,records,_=fixture
    queue=ProcessingQueue(max_running=1)
    for group,user in zip(records,users):
        for row in group:queue.enqueue(row['id'],user)
    first=queue.claim('worker-one')
    assert first['user_id']==users[0]
    assert queue.claim('other-worker') is None
    assert queue.heartbeat(first['id'],first['lease_token'])
    queue.fail(first['id'],first['lease_token'])
    second=queue.claim('worker-one')
    assert second['user_id']==users[1]
    with db.get_connection() as conn,conn.cursor() as cur:
        cur.execute('UPDATE processing_jobs SET lease_expires_at=DATE_SUB(NOW(),INTERVAL 1 SECOND) WHERE id=%s',(second['id'],));conn.commit()
    third=queue.claim('replacement')
    assert third and third['user_id']==users[2]
    assert queue.finish(second['id'],second['lease_token'],{}, {})=='STALE'
    assert queue.latest(records[1][0]['id'],users[1])['status']=='QUEUED'


def test_manual_edit_or_verification_cannot_be_overwritten(fixture):
    users,records,service=fixture
    queue=ProcessingQueue()
    row=records[0][0]
    job=queue.enqueue(row['id'],users[0]);claim=queue.claim('w')
    service.verify_record(row['id'],users[0],'PT HUMAN','Jl. Corrected','2016','SOBEK')
    state=queue.finish(job['id'],claim['lease_token'],{'uraian_informasi':'PT AI','alamat':'Jl. AI'},{'duration_seconds':1})
    assert state=='STALE'
    actual=service.records(row['archive_session_id'],users[0])[0]
    assert actual['uraian_informasi']=='PT HUMAN' and actual['tahun']=='2016'
    assert actual['verification_status']=='TERVERIFIKASI'


def test_finish_and_cancel_are_fenced_and_idempotent(fixture):
    users,records,service=fixture;queue=ProcessingQueue();row=records[0][0]
    queued=queue.enqueue(row['id'],users[0]);claim=queue.claim('w')
    assert queue.context(claim['id'],claim['lease_token'])['id']==row['id']
    assert queue.finish(queued['id'],claim['lease_token'],{'uraian_informasi':'PT AI','alamat':'Jl. AI'},{'duration_seconds':1.2,'method':'ocr_gemma'})=='SUCCEEDED'
    assert queue.finish(queued['id'],claim['lease_token'],{}, {})=='STALE'
    latest=queue.latest(row['id'],users[0]);assert latest['status']=='SUCCEEDED'
    actual=service.records(row['archive_session_id'],users[0])[0]
    assert actual['uraian_informasi']=='PT AI' and actual['nomor_berkas'] is None
    assert json.loads(actual['extraction_metadata'])['method']=='ocr_gemma'
    next_job=queue.enqueue(row['id'],users[0]);queue.cancel(next_job['id'],users[0])
    assert queue.latest(row['id'],users[0])['status']=='CANCELLED'
    assert queue.claim('w') is None


def test_worker_processing_occurs_outside_db_lock(fixture):
    users,records,service=fixture;queue=ProcessingQueue();row=records[0][0]
    queue.enqueue(row['id'],users[0])
    def processor(record,job):
        # The original can be edited while inference is running; no transaction held.
        service.save_corrections(record['id'],users[0],'PT MANUAL','Jl. Manual','2015','BAIK')
        return {'uraian_informasi':'PT AI','alamat':'Jl. AI'},{'method':'ocr_gemma'},''
    result=ProcessingWorker(queue,processor,worker_id='test-worker').run_once()
    assert result['status']=='STALE'
    assert service.records(row['archive_session_id'],users[0])[0]['uraian_informasi']=='PT MANUAL'


def test_expired_lease_cannot_be_renewed_or_commit(fixture):
    users,records,service=fixture;queue=ProcessingQueue();row=records[0][0]
    queue.enqueue(row['id'],users[0]);job=queue.claim('expired-worker')
    with db.get_connection() as conn,conn.cursor() as cur:
        cur.execute('UPDATE processing_jobs SET lease_expires_at=DATE_SUB(NOW(),INTERVAL 1 SECOND) WHERE id=%s',(job['id'],));conn.commit()
    assert queue.heartbeat(job['id'],job['lease_token']) is False
    assert queue.finish(job['id'],job['lease_token'],{'uraian_informasi':'LATE'}, {})=='STALE'
    assert service.records(row['archive_session_id'],users[0])[0]['uraian_informasi']==''


def test_worker_failure_redacts_exception_and_does_not_allocate_number(fixture):
    users,records,service=fixture;queue=ProcessingQueue();row=records[0][0]
    queue.enqueue(row['id'],users[0])
    def broken(*_):raise RuntimeError('PRIVATE OCR DOCUMENT TEXT')
    result=ProcessingWorker(queue,broken,worker_id='broken-test-worker').run_once()
    assert result['status']=='FAILED'
    status=queue.latest(row['id'],users[0]);assert 'PRIVATE' not in status['failure_reason']
    assert service.session(row['archive_session_id'],users[0])['next_file_number']==1


def test_queue_load_cli_uses_real_db_and_labels_simulation():
    from benchmarks.load_test import run_load_test
    result=run_load_test(clients=3,workers=1,engine='simulated')
    assert result['successful_jobs']==3
    assert result['max_observed_running']<=1
    assert result['engine']=='simulated' and result['google_form_submissions']==0
    assert result['enqueue']['p95_seconds']>=0
    assert result['end_to_end']['p95_seconds']>=result['queue_wait']['p95_seconds']


def test_full_queue_keeps_durable_intent_and_schedules_after_capacity_returns(fixture):
    users, records, _ = fixture
    queue = ProcessingQueue(max_pending=1, max_per_user=1)
    queue.enqueue(records[0][0]['id'], users[0])
    for _ in range(3):
        queue.request(records[1][0]['id'], users[1])
    assert queue.latest(records[1][0]['id'], users[1])['status'] == 'DEFERRED'
    first = queue.claim('first')
    queue.finish(first['id'], first['lease_token'], {'nama_perusahaan':'PT A','alamat':'Jl. A'}, {})
    second = queue.claim('second')
    assert second['record_id'] == records[1][0]['id']
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute('SELECT COUNT(*) AS n FROM processing_jobs WHERE record_id=%s', (second['record_id'],))
        assert cur.fetchone()['n'] == 1
    queue.finish(second['id'], second['lease_token'], {}, {'method':'manual'})
    stored = queue.service.records(records[1][0]['archive_session_id'], users[1])[0]
    assert stored['verification_status'] == 'PERLU_INPUT_MANUAL'
    assert json.loads(stored['extraction_metadata'])['extraction_quality'] == 'EMPTY'


def test_upload_intent_and_draft_commit_together_and_uuid_retry_is_idempotent(fixture):
    users, records, service = fixture
    session_id = records[0][0]['archive_session_id']
    identifier = str(uuid.uuid4())
    row = service.create_draft(session_id, users[0], identifier, auto_process=True)
    assert service.create_draft(session_id, users[0], identifier, auto_process=True)['id'] == row['id']
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute('SELECT status,COUNT(*) AS n FROM processing_requests WHERE record_id=%s GROUP BY status', (row['id'],))
        assert cur.fetchone() == {'status':'WAITING','n':1}
    assert service.session(session_id, users[0])['next_file_number'] == 1


def test_deferred_ai_intent_cannot_override_later_human_edit(fixture):
    users, records, service = fixture
    queue = ProcessingQueue(max_pending=1, max_per_user=1)
    queue.enqueue(records[0][0]['id'], users[0])
    queue.request(records[1][0]['id'], users[1])
    row = records[1][0]
    service.save_corrections(row['id'], users[1], 'PT MANUSIA', 'Jl. Koreksi', '2015','BAIK',
                             expected_version=row['row_version'])
    first = queue.claim('first'); queue.fail(first['id'], first['lease_token'])
    assert queue.claim('second') is None
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute('SELECT status FROM processing_requests WHERE record_id=%s', (row['id'],))
        assert cur.fetchone()['status'] == 'CANCELLED'
    assert service.records(row['archive_session_id'], users[1])[0]['uraian_informasi'] == 'PT MANUSIA'
