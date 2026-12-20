"""Opt-in integration against an isolated MySQL/MariaDB database.

ARSIP_MYSQL_TEST=1 MYSQL_DATABASE=arsip_test ... python -m unittest discover ...
Creates only uniquely named test users/boxes and removes its own rows afterward.
"""
from __future__ import annotations

import os
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

from modules.archive_session_manager import ArchiveService, WorkflowError


@unittest.skipUnless(os.getenv('ARSIP_MYSQL_TEST') == '1', 'Dedicated MySQL integration environment not enabled')
class MySQLWorkflowTests(unittest.TestCase):
    def setUp(self):
        from modules.db_manager import MYSQL_DATABASE, MYSQL_HOST, get_connection
        if not MYSQL_DATABASE.endswith('_test') or MYSQL_HOST not in ('localhost','127.0.0.1'):
            self.fail('Integration tests require a local database name ending _test.')
        self.factory=get_connection
        self.prefix='wf_'+uuid.uuid4().hex[:12]
        self.ids=[]
        with self.factory() as conn:
            with conn.cursor() as cur:
                for suffix,role in (('a','petugas'),('b','petugas'),('admin','admin')):
                    cur.execute('INSERT INTO users(username,full_name,password_hash,role,google_form_officer) '
                                'VALUES(%s,%s,%s,%s,%s)',(self.prefix+suffix,'Petugas '+suffix,'unused-test-hash',role,'Petugas '+suffix))
                    self.ids.append(cur.lastrowid)
            conn.commit()
        self.user,self.other,self.admin=self.ids
        self.service=ArchiveService(self.factory,submission_validator=lambda row: None, session_validator=lambda user, box: None, document_validator=lambda row: None)
    def tearDown(self):
        if not hasattr(self,'factory'):return
        with self.factory() as conn:
            with conn.cursor() as cur:
                marks=','.join(['%s']*len(self.ids))
                cur.execute('DELETE FROM arsip_siup WHERE user_id IN ('+marks+')',tuple(self.ids))
                cur.execute('DELETE FROM archive_sessions WHERE assigned_user_id IN ('+marks+')',tuple(self.ids))
                cur.execute('DELETE FROM audit_logs WHERE user_id IN ('+marks+')',tuple(self.ids))
                cur.execute('DELETE FROM users WHERE id IN ('+marks+')',tuple(self.ids))
            conn.commit()
    def start(self):
        session=self.service.start_session(self.user,self.prefix,'2015',75,'BAIK')
        with self.factory() as c,c.cursor() as q:
            q.execute("UPDATE archive_sessions SET submission_mode='PER_RECORD' WHERE id=%s",(session['id'],));c.commit()
        return self.service.session(session['id'],self.user)
    def verified(self,session,year='2015'):
        row=self.service.create_draft(session['id'],self.user,str(uuid.uuid4()))
        return self.service.verify_record(row['id'],self.user,'PT MAJU BERSAMA','Jl. Raya Darmo No. 25, Surabaya',year,'BAIK')
    def open(self,row):
        self.service.prepare_submission(row['id'],self.user)
        return self.service.mark_form_opened(row['id'],self.user)
    def race(self, functions):
        barrier=threading.Barrier(len(functions))
        def work(fn):
            barrier.wait(timeout=10)
            try:return fn()
            except WorkflowError as exc:
                return exc
        with ThreadPoolExecutor(max_workers=len(functions)) as pool:
            return list(pool.map(work,functions))
    def test_concurrent_double_confirmation_allocates_once(self):
        session=self.start()
        row=self.open(self.verified(session))
        results=self.race([lambda:self.service.confirm_submission(row['id'],self.user)]*6)
        self.assertTrue(all(isinstance(r,dict) for r in results),results)
        self.assertEqual({r['nomor_berkas'] for r in results},{1})
        self.assertEqual(self.service.session(session['id'],self.user)['next_file_number'],2)
        with self.factory() as c:
            with c.cursor() as q:
                q.execute("SELECT COUNT(*) AS total FROM audit_logs WHERE user_id=%s AND action='SUBMISSION_CONFIRMED'",(self.user,))
                self.assertEqual(q.fetchone()['total'],1)
    def test_concurrent_same_box_assignment_has_single_owner(self):
        results=self.race([lambda:self.service.start_session(self.user,self.prefix,'2015'),
                           lambda:self.service.start_session(self.other,self.prefix,'2015')])
        self.assertEqual(sum(isinstance(r,dict) for r in results),1,results)
        with self.factory() as c:
            with c.cursor() as q:
                q.execute('SELECT COUNT(*) AS total FROM archive_sessions WHERE box_number=%s',(self.prefix,))
                self.assertEqual(q.fetchone()['total'],1)
    def test_concurrent_draft_idempotency(self):
        session=self.start()
        draft_id=str(uuid.uuid4())
        results=self.race([lambda:self.service.create_draft(session['id'],self.user,draft_id)]*5)
        self.assertTrue(all(isinstance(r,dict) for r in results),results)
        self.assertEqual(len({r['id'] for r in results}),1)
        self.assertEqual(len(self.service.records(session['id'],self.user)),1)
        self.assertEqual(self.service.session(session['id'],self.user)['next_file_number'],1)
    def test_concurrent_queue_preparation_reserves_only_head(self):
        session=self.start()
        a,b=self.verified(session),self.verified(session)
        results=self.race([lambda:self.service.prepare_submission(a['id'],self.user),
                           lambda:self.service.prepare_submission(b['id'],self.user)])
        self.assertIsInstance(results[0],dict)
        self.assertIsInstance(results[1],WorkflowError)
        rows=self.service.records(session['id'],self.user)
        self.assertEqual([r['provisional_file_number'] for r in rows],[1,None])
    def test_legacy_per_record_75_document_recovery_scenario(self):
        session=self.start()
        for number in range(1,76):
            row=self.open(self.verified(session,'2016' if number==25 else '2015'))
            if number==40:
                self.service.fail_submission(row['id'],self.user,'Tes kegagalan jaringan')
                self.assertEqual(self.service.session(session['id'],self.user)['next_file_number'],40)
                self.open(row)
            if number==50:
                self.service=ArchiveService(self.factory,submission_validator=lambda row:None, session_validator=lambda user, box: None, document_validator=lambda row: None)
                self.assertEqual(self.service.records(session['id'],self.user)[-1]['google_form_status'],'FORM_OPENED')
            self.assertEqual(self.service.confirm_submission(row['id'],self.user)['nomor_berkas'],number)
        rows=self.service.records(session['id'],self.user)
        self.assertEqual(len(rows),75)
        self.assertEqual([r['nomor_berkas'] for r in rows],list(range(1,76)))
        self.assertEqual(rows[24]['tahun'],'2016')
        self.assertEqual(rows[25]['tahun'],'2015')
        complete=self.service.complete_session(session['id'],self.user,True)
        self.assertEqual(complete['confirmed_count'],75)
        self.assertEqual(complete['pending_count'],0)
        self.assertEqual(complete['status'],'COMPLETED')
        self.assertEqual(self.service.start_session(self.user,self.prefix+'next','2016')['next_file_number'],1)
    def test_legacy_reconciliation_does_not_modify_existing_record(self):
        with self.factory() as c:
            with c.cursor() as q:
                q.execute("INSERT INTO arsip_siup(user_id,petugas,uraian_informasi,alamat,nomor_boks,nomor_berkas) "
                          "VALUES(%s,'Lama','PT LAMA','Jl. Lama',%s,14)",(self.user,self.prefix))
            c.commit()
        with self.assertRaises(WorkflowError):self.start()
        session=self.service.start_session(self.user,self.prefix,'2015',reconciled_next=15)
        self.assertEqual(session['next_file_number'],15)
        with self.factory() as c,c.cursor() as q:
            q.execute("UPDATE archive_sessions SET submission_mode='PER_RECORD' WHERE id=%s",(session['id'],));c.commit()
        row=self.open(self.verified(session))
        self.assertEqual(self.service.confirm_submission(row['id'],self.user)['nomor_berkas'],15)
        with self.factory() as c:
            with c.cursor() as q:
                q.execute('SELECT uraian_informasi,google_form_status FROM arsip_siup WHERE nomor_boks=%s AND nomor_berkas=14',(self.prefix,))
                self.assertEqual(q.fetchone(),{'uraian_informasi':'PT LAMA','google_form_status':'LEGACY_UNRECONCILED'})
    def test_default_validator_receives_provisional_number(self):
        session=self.start()
        row=self.verified(session)
        def validate(candidate):
            self.assertEqual(candidate['provisional_file_number'],1)
        service=ArchiveService(self.factory,submission_validator=validate, session_validator=lambda user, box: None, document_validator=lambda row: None)
        self.assertEqual(service.prepare_submission(row['id'],self.user)['provisional_file_number'],1)
    def test_same_officer_cannot_start_concurrent_boxes(self):
        results=self.race([lambda:self.service.start_session(self.user,self.prefix,'2015'),
                           lambda:self.service.start_session(self.user,self.prefix+'b','2015')])
        self.assertEqual(sum(isinstance(r,dict) for r in results),1,results)


if __name__=='__main__':unittest.main()
