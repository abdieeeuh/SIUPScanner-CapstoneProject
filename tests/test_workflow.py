"""Business acceptance tests using SQL storage; real MySQL locking tested separately."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
import pytest
import uuid
from contextlib import contextmanager
from pathlib import Path

from modules.archive_session_manager import ArchiveService, WorkflowError
from modules.archive_numbering import valid_box


class Cursor:
    def __init__(self, conn):
        self.cursor = conn.cursor()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.cursor.close()
    def execute(self, sql, args=()):
        if sql.startswith('SET TRANSACTION ISOLATION'): return None
        return self.cursor.execute(sql.replace('%s', '?').replace(' FOR UPDATE', ''), args)
    def fetchone(self):
        row = self.cursor.fetchone()
        return dict(row) if row is not None else None
    def fetchall(self):
        return [dict(row) for row in self.cursor.fetchall()]
    @property
    def lastrowid(self):
        return self.cursor.lastrowid
    @property
    def rowcount(self):
        return self.cursor.rowcount


class Connection:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
    def cursor(self):
        return Cursor(self.conn)
    def commit(self):
        self.conn.commit()
    def rollback(self):
        self.conn.rollback()


SCHEMA = """
CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, role TEXT,
 is_active INTEGER DEFAULT 1, must_change_password INTEGER DEFAULT 0, google_form_officer TEXT);
INSERT INTO users VALUES(1,'a','Petugas A','petugas',1,0,'Petugas A');
INSERT INTO users VALUES(2,'b','Petugas B','petugas',1,0,'Petugas B');
INSERT INTO users VALUES(3,'admin','Admin','admin',1,0,NULL);
CREATE TABLE archive_sessions(id INTEGER PRIMARY KEY AUTOINCREMENT, box_number TEXT,
 assigned_user_id INTEGER, default_year TEXT, default_quantity INTEGER DEFAULT 1,
 default_condition TEXT, estimated_document_count INTEGER, status TEXT,
 submission_mode TEXT DEFAULT 'PER_RECORD', workflow_stage TEXT DEFAULT 'COLLECTING',restore_review_required INTEGER DEFAULT 0,
 next_file_number INTEGER DEFAULT 1, started_at TEXT DEFAULT CURRENT_TIMESTAMP,
 completed_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE UNIQUE INDEX live_box ON archive_sessions(box_number) WHERE status IN ('ACTIVE','PAUSED');
CREATE UNIQUE INDEX live_user ON archive_sessions(assigned_user_id) WHERE status IN ('ACTIVE','PAUSED');
CREATE TABLE arsip_siup(id INTEGER PRIMARY KEY AUTOINCREMENT, draft_id TEXT UNIQUE,
 archive_session_id INTEGER, queue_order INTEGER DEFAULT 0, user_id INTEGER, petugas TEXT,
 officer_form_mapping_snapshot TEXT, uraian_informasi TEXT DEFAULT '', alamat TEXT DEFAULT '',
 tahun TEXT, tingkat_perkembangan TEXT, jumlah INTEGER, nomor_boks TEXT, nomor_berkas INTEGER,
 provisional_file_number INTEGER, folder_arsip TEXT, file_sha256 TEXT, extraction_method TEXT,
 original_ai_output TEXT, extraction_metadata TEXT, inference_duration REAL, ocr_text TEXT, verification_status TEXT,
 verified_by INTEGER, verified_at TEXT, google_form_status TEXT, google_form_opened_at TEXT,
 submission_confirmed_at TEXT, submission_confirmed_by INTEGER, confirmation_method TEXT,
 remote_response_id TEXT, failure_reason TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT DEFAULT CURRENT_TIMESTAMP, row_version INTEGER DEFAULT 0,
 duplicate_review TEXT, UNIQUE(nomor_boks,nomor_berkas));
CREATE TABLE audit_logs(id INTEGER PRIMARY KEY, user_id INTEGER, username TEXT, action TEXT,
 target TEXT, detail TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE processing_requests(record_id INTEGER PRIMARY KEY, status TEXT, failure_reason TEXT);
"""


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / 'test.sqlite')
        conn = sqlite3.connect(self.path)
        conn.executescript(SCHEMA)
        conn.close()
        self.service = ArchiveService(self.factory, submission_validator=lambda row: None,
            session_validator=lambda user, box: None, document_validator=lambda row: None)
    def tearDown(self):
        self.tmp.cleanup()
    @contextmanager
    def factory(self, **kwargs):
        conn = Connection(self.path)
        try:
            yield conn
        finally:
            conn.conn.close()
    def sql(self, query, args=()):
        conn = sqlite3.connect(self.path)
        try:
            conn.execute(query, args)
            conn.commit()
        finally:
            conn.close()
    def start(self, box='125', estimated=75):
        session=self.service.start_session(1, box, '2015', estimated, 'BAIK')
        self.sql("UPDATE archive_sessions SET submission_mode='PER_RECORD' WHERE id=?",(session['id'],))
        return self.service.session(session['id'],1)
    def draft(self, session):
        return self.service.create_draft(session['id'], 1, str(uuid.uuid4()), folder='drafts/local')
    def verified(self, session, year='2015'):
        row = self.draft(session)
        return self.service.verify_record(row['id'], 1, 'PT MAJU BERSAMA',
             'Jl. Raya Darmo No. 25, Surabaya', year, 'BAIK')
    def submit(self, row):
        # Existing pre-batch sessions retain their old confirmation protocol.
        self.sql("UPDATE archive_sessions SET submission_mode='PER_RECORD' WHERE id=?",(row['archive_session_id'],))
        self.service.prepare_submission(row['id'], 1)
        self.service.mark_form_opened(row['id'], 1)
        return self.service.confirm_submission(row['id'], 1)
    def test_new_box_and_leading_zero(self):
        session = self.start('00125')
        self.assertEqual(session['box_number'], '00125')
        self.assertEqual(session['next_file_number'], 1)
        self.assertEqual(valid_box('00073'), '00073')
        self.assertEqual(valid_box('BOX-A'), 'BOX-A')
    def test_upload_extract_verify_do_not_increment(self):
        session = self.start()
        row = self.draft(session)
        row = self.service.save_extraction(row['id'], 1,
            {'uraian_informasi':'PT MAJU BERSAMA','alamat':'Jl. Darmo'},
            {'method':'ocr_gemma','original_ai_output':{'nama_perusahaan':'PT MAJU BERSAMA','alamat':'Jl. Darmo'},'duration_seconds':1.2}, 'ocr')
        self.service.verify_record(row['id'], 1, 'PT MAJU', 'Jl. Darmo', '2015', 'BAIK')
        self.assertEqual(self.service.sessions(1)[0]['next_file_number'], 1)
        self.assertIsNone(row['nomor_berkas'])
    def test_form_open_and_failure_retry_do_not_increment(self):
        session = self.start()
        row = self.verified(session)
        pending = self.service.prepare_submission(row['id'],1)
        self.assertEqual(pending['provisional_file_number'],1)
        self.service.mark_form_opened(row['id'],1)
        self.service.fail_submission(row['id'],1,'Jaringan terputus')
        retry = self.service.prepare_submission(row['id'],1)
        self.assertEqual(retry['provisional_file_number'],1)
        self.assertEqual(self.service.sessions(1)[0]['next_file_number'],1)
    def test_confirmation_is_idempotent(self):
        session = self.start()
        row = self.verified(session)
        first = self.submit(row)
        second = self.service.confirm_submission(row['id'],1)
        self.assertEqual(first['nomor_berkas'],1)
        self.assertEqual(second['nomor_berkas'],1)
        self.assertEqual(second['confirmation_method'],'OFFICER_CONFIRMED')
        self.assertEqual(self.service.sessions(1)[0]['next_file_number'],2)
    def test_queue_reservation_blocks_other_records(self):
        session = self.start()
        first, second = self.verified(session),self.verified(session)
        with self.assertRaises(WorkflowError):
            self.service.prepare_submission(second['id'],1)
        self.service.prepare_submission(first['id'],1)
        with self.assertRaises(WorkflowError):
            self.service.prepare_submission(second['id'],1)
        self.submit(first)
        self.assertEqual(self.service.prepare_submission(second['id'],1)['provisional_file_number'],2)
    def test_mapping_missing_drafts_allowed_submission_blocked(self):
        self.sql('UPDATE users SET google_form_officer=NULL WHERE id=1')
        session = self.start()
        row = self.verified(session)
        with self.assertRaises(WorkflowError):
            self.service.prepare_submission(row['id'],1)
        self.sql("UPDATE users SET google_form_officer='Petugas A' WHERE id=1")
        self.assertEqual(self.service.prepare_submission(row['id'],1)['officer_form_mapping_snapshot'],'Petugas A')
    def test_officer_cannot_take_another_box_or_record(self):
        session = self.start()
        row = self.verified(session)
        for call in (lambda:self.service.records(session['id'],2),
                     lambda:self.service.confirm_submission(row['id'],2),
                     lambda:self.service.start_session(2,'125','2015')):
            with self.assertRaises(WorkflowError):
                call()
    def test_same_officer_cannot_start_two_boxes(self):
        self.start()
        with self.assertRaises(WorkflowError):
            self.start('126')
    def test_year_override_and_defaults_do_not_change_history(self):
        session = self.start()
        old = self.verified(session,'2016')
        self.submit(old)
        self.assertEqual(self.draft(session)['tahun'],'2015')
        self.service.update_defaults(session['id'],1,'2017','SOBEK')
        self.assertEqual(self.draft(session)['tahun'],'2017')
        records = self.service.records(session['id'],1)
        self.assertEqual(next(r for r in records if r['id']==old['id'])['tahun'],'2016')
    def test_pause_resume_and_fresh_service_recovery(self):
        session = self.start()
        row = self.verified(session)
        self.service.prepare_submission(row['id'],1)
        self.service.mark_form_opened(row['id'],1)
        self.service.pause_session(session['id'],1)
        recovered = ArchiveService(self.factory, submission_validator=lambda row: None, session_validator=lambda user, box: None, document_validator=lambda row: None)
        self.assertEqual(recovered.sessions(1)[0]['status'],'PAUSED')
        self.assertEqual(recovered.records(session['id'],1)[0]['google_form_status'],'FORM_OPENED')
        recovered.resume_session(session['id'],1)
        self.assertEqual(recovered.confirm_submission(row['id'],1)['nomor_berkas'],1)
    def test_completion_requires_physical_confirmation_and_resolved_drafts(self):
        session = self.start()
        with self.assertRaises(WorkflowError):
            self.service.complete_session(session['id'],1,False)
        row = self.verified(session)
        with self.assertRaises(WorkflowError):
            self.service.complete_session(session['id'],1,True)
        self.submit(row)
        done = self.service.complete_session(session['id'],1,True)
        self.assertEqual(done['status'],'COMPLETED')
        self.assertEqual(self.start('126')['next_file_number'],1)
    def test_reassignment_admin_only_preserves_history(self):
        session = self.start()
        row = self.verified(session)
        self.submit(row)
        with self.assertRaises(WorkflowError):
            self.service.reassign_session(session['id'],2,2,'Ganti shift')
        self.service.reassign_session(session['id'],3,2,'Ganti shift')
        self.assertEqual(self.service.records(session['id'],2)[0]['petugas'],'Petugas A')
        with self.assertRaises(WorkflowError):
            self.service.records(session['id'],1)
    def test_inactive_and_temporary_password_blocked(self):
        self.sql('UPDATE users SET is_active=0 WHERE id=1')
        with self.assertRaises(WorkflowError): self.start()
        self.sql('UPDATE users SET is_active=1,must_change_password=1 WHERE id=1')
        with self.assertRaises(WorkflowError): self.start()
    def test_confirm_requires_form_opened(self):
        session = self.start()
        row = self.verified(session)
        with self.assertRaises(WorkflowError): self.service.confirm_submission(row['id'],1)
        self.service.prepare_submission(row['id'],1)
        with self.assertRaises(WorkflowError): self.service.confirm_submission(row['id'],1)
    def test_idempotent_draft(self):
        session = self.start()
        key = str(uuid.uuid4())
        a=self.service.create_draft(session['id'],1,key)
        b=self.service.create_draft(session['id'],1,key)
        self.assertEqual(a['id'],b['id'])
        self.assertEqual(len(self.service.records(session['id'],1)),1)
    def test_snapshot_unchanged_after_user_edit(self):
        session=self.start()
        row=self.verified(session)
        self.assertEqual(self.submit(row)['petugas'],'Petugas A')
        self.sql("UPDATE users SET full_name='Nama Baru',google_form_officer='Baru' WHERE id=1")
        self.assertEqual(self.service.records(session['id'],1)[0]['officer_form_mapping_snapshot'],'Petugas A')
    def test_stale_mapping_blocks_until_explicit_refresh_and_reverification(self):
        session=self.start()
        row=self.verified(session)
        self.sql("UPDATE users SET google_form_officer='Mapping Baru' WHERE id=1")
        with self.assertRaises(WorkflowError):self.service.prepare_submission(row['id'],1)
        self.service.refresh_officer_mapping(row['id'],1)
        with self.assertRaises(WorkflowError):self.service.prepare_submission(row['id'],1)
        row=self.service.verify_record(row['id'],1,'PT A','Jl. A','2015','BAIK')
        self.assertEqual(self.service.prepare_submission(row['id'],1)['officer_form_mapping_snapshot'],'Mapping Baru')
    def test_validation_rejects_blank_invalid_year_condition_and_uuid(self):
        for box,year in (('',2015),('125','bad')):
            with self.assertRaises(WorkflowError): self.service.start_session(1,box,year)
        session=self.start()
        with self.assertRaises(WorkflowError): self.service.create_draft(session['id'],1,'../file')
        row=self.draft(session)
        for args in (('', 'Jl. Darmo','2015','BAIK'),('PT X','','2015','BAIK'),
                     ('PT X','Jl. Darmo','bad','BAIK'),('PT X','Jl. Darmo','2015','LAIN')):
            with self.assertRaises(WorkflowError): self.service.verify_record(row['id'],1,*args)
    def test_mandatory_75_document_simulation(self):
        session = self.start()
        for number in range(1,76):
            row=self.verified(session,'2016' if number==25 else '2015')
            self.service.prepare_submission(row['id'],1)
            self.service.mark_form_opened(row['id'],1)
            if number==40:
                self.service.fail_submission(row['id'],1,'Form gagal')
                self.assertEqual(self.service.sessions(1)[0]['next_file_number'],40)
                self.service.prepare_submission(row['id'],1)
                self.service.mark_form_opened(row['id'],1)
            if number==50: self.service=ArchiveService(self.factory, submission_validator=lambda row: None, session_validator=lambda user, box: None, document_validator=lambda row: None)
            self.assertEqual(self.service.confirm_submission(row['id'],1)['nomor_berkas'],number)
        rows=self.service.records(session['id'],1)
        self.assertEqual(len(rows),75)
        self.assertEqual(sum(r['tahun']=='2016' for r in rows),1)
        self.assertEqual(self.service.complete_session(session['id'],1,True)['status'],'COMPLETED')
    def test_box_counts_not_fixed(self):
        for count in (2,60,80,81):
            session=self.start(str(count),estimated=1)
            for _ in range(count): self.submit(self.verified(session))
            self.assertEqual(self.service.sessions(1)[0]['status'],'ACTIVE')
            self.service.complete_session(session['id'],1,True)
    def test_queue_reorder_before_reservation_only(self):
        session=self.start()
        a,b=self.verified(session),self.verified(session)
        self.service.reorder_queue(session['id'],1,[b['id'],a['id']])
        self.service.prepare_submission(b['id'],1)
        with self.assertRaises(WorkflowError): self.service.reorder_queue(session['id'],1,[a['id'],b['id']])
    def test_rollback_on_validation_preserves_state(self):
        session=self.start()
        row=self.verified(session)
        with self.assertRaises(WorkflowError): self.service.verify_record(row['id'],1,'','','2015','BAIK')
        self.assertEqual(self.service.records(session['id'],1)[0]['uraian_informasi'],'PT MAJU BERSAMA')


    def test_reassignment_transfers_only_unreserved_draft_identity(self):
        session=self.start()
        historical=self.verified(session)
        self.submit(historical)
        draft=self.verified(session)
        self.service.reassign_session(session['id'],3,2,'Ganti petugas')
        rows=self.service.records(session['id'],2)
        old=next(r for r in rows if r['id']==historical['id'])
        new=next(r for r in rows if r['id']==draft['id'])
        self.assertEqual(old['petugas'],'Petugas A')
        self.assertEqual(new['petugas'],'Petugas B')
        self.assertEqual(new['user_id'],2)
        self.assertEqual(new['officer_form_mapping_snapshot'],'Petugas B')
        self.assertNotEqual(new['verification_status'],'TERVERIFIKASI')
        with self.assertRaises(WorkflowError):self.service.prepare_submission(draft['id'],2)
    def test_reassignment_reserved_submission_blocked_until_reconciled(self):
        session=self.start()
        row=self.verified(session)
        self.service.prepare_submission(row['id'],1)
        with self.assertRaises(WorkflowError):self.service.reassign_session(session['id'],3,2,'Ganti')
        self.service.reset_submission(row['id'],1,True,'Petugas memeriksa form, belum dikirim')
        self.service.reassign_session(session['id'],3,2,'Ganti')
        self.assertEqual(self.service.sessions(2)[0]['id'],session['id'])
    def test_reconciliation_requires_explicit_check_then_correction(self):
        session=self.start()
        row=self.verified(session)
        self.service.prepare_submission(row['id'],1)
        self.service.mark_form_opened(row['id'],1)
        with self.assertRaises(WorkflowError):self.service.reset_submission(row['id'],1,False,'Belum dicek')
        with self.assertRaises(WorkflowError):self.service.save_corrections(row['id'],1,'PT B','Jl. B','2015','BAIK')
        self.service.reset_submission(row['id'],1,True,'Sudah diperiksa; belum terkirim')
        saved=self.service.save_corrections(row['id'],1,'PT B','Jl. B','2015','BAIK')
        self.assertIsNone(saved['provisional_file_number'])
        self.assertEqual(self.service.sessions(1)[0]['next_file_number'],1)
        with self.assertRaises(WorkflowError):self.service.prepare_submission(row['id'],1)
    def test_discard_retains_audit_and_number_and_allows_completion(self):
        session=self.start()
        row=self.draft(session)
        discarded=self.service.discard_draft(row['id'],1,'Salah unggah')
        self.assertEqual(discarded['google_form_status'],'DISCARDED')
        self.assertIsNone(discarded['nomor_berkas'])
        self.assertEqual(self.service.session(session['id'],1)['pending_count'],0)
        self.assertEqual(self.service.session(session['id'],1)['total'],0)
        self.assertEqual(self.service.complete_session(session['id'],1,True)['status'],'COMPLETED')
        self.assertEqual(len(self.service.records(session['id'],1)),1)
    def test_reserved_cannot_be_discarded(self):
        session=self.start()
        row=self.verified(session)
        self.service.prepare_submission(row['id'],1)
        with self.assertRaises(WorkflowError):self.service.discard_draft(row['id'],1,'Salah')
    def test_corrupted_reservation_does_not_get_silently_overwritten(self):
        session=self.start()
        row=self.verified(session)
        self.sql('UPDATE arsip_siup SET provisional_file_number=99 WHERE id=?',(row['id'],))
        with self.assertRaises(WorkflowError):self.service.prepare_submission(row['id'],1)
        self.assertEqual(self.service.records(session['id'],1)[0]['provisional_file_number'],99)
    def test_ai_provenance_persisted_and_manual_edit_does_not_replace_it(self):
        import json
        session=self.start()
        row=self.draft(session)
        original={'nama_perusahaan':'PT Awal','alamat':'Jl. Awal'}
        meta={'method':'ocr_gemma','original_ai_output':original,'duration_seconds':1.2,
              'model_info':{'digest':'real-test-digest'},'warnings':['Periksa alamat'],'conflicts':True}
        self.service.save_extraction(row['id'],1,{'uraian_informasi':'PT Awal','alamat':'Jl. Awal'},meta)
        updated=self.service.verify_record(row['id'],1,'PT Koreksi','Jl. Koreksi','2015','BAIK')
        self.assertEqual(json.loads(updated['original_ai_output']),original)
        self.assertEqual(json.loads(updated['extraction_metadata']),meta)
    def test_null_company_is_not_stringified(self):
        session=self.start()
        row=self.draft(session)
        with self.assertRaises(WorkflowError):self.service.verify_record(row['id'],1,None,'Jl. Darmo','2015','BAIK')
    def test_completion_rejects_corrupted_sequence(self):
        session=self.start()
        row=self.submit(self.verified(session))
        self.sql('UPDATE arsip_siup SET nomor_berkas=4 WHERE id=?',(row['id'],))
        with self.assertRaises(WorkflowError):self.service.complete_session(session['id'],1,True)
    def test_explicit_refresh_mapping_invalidates_verification(self):
        session=self.start()
        row=self.verified(session)
        self.sql("UPDATE users SET google_form_officer='Petugas A Baru' WHERE id=1")
        changed=self.service.refresh_officer_mapping(row['id'],1)
        self.assertEqual(changed['officer_form_mapping_snapshot'],'Petugas A Baru')
        self.assertEqual(changed['google_form_status'],'DRAFT')
        self.assertIsNone(changed['verified_by'])


if __name__ == '__main__': unittest.main()


def test_multiple_cancelled_drafts_do_not_block_box_completion(tmp_path):
    # The SQL-backed test harness below uses independent persistent storage.
    case=WorkflowTests('test_discard_retains_audit_and_number_and_allows_completion')
    case.setUp()
    try:
        session=case.start()
        for _ in range(2):
            row=case.draft(session)
            case.service.discard_draft(row['id'],1,'Salah unggah')
        assert case.service.complete_session(session['id'],1,True)['status']=='COMPLETED'
    finally:case.tearDown()


def test_administrator_can_recover_storage_after_officer_handover(tmp_path):
    from unittest.mock import patch
    case=WorkflowTests('test_reassignment_admin_only_preserves_history');case.setUp()
    try:
        session=case.start();row=case.verified(session);case.submit(row)
        case.service.reassign_session(session['id'],3,2,'Ganti petugas setelah submission')
        folder=tmp_path/'final';folder.mkdir()
        with patch('modules.storage_manager.STORAGE_ROOT',tmp_path):
            with pytest.raises(WorkflowError):case.service.update_storage(row['id'],1,str(folder))
            recovered=case.service.update_storage(row['id'],3,str(folder))
        assert recovered['folder_arsip']==str(folder)
        assert recovered['petugas']=='Petugas A'
    finally:case.tearDown()
