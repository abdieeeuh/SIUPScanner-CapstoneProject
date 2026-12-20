"""Persistent box sessions and physical-hardfile drafts backed by transactional MySQL.

The injected connection factory is for testing; production always uses MySQL.
All archive mutations lock the session before its records. Official numbers are
allocated only by confirm_submission, inherited from SubmissionMixin.
"""
from __future__ import annotations

import json
import re
import uuid
from contextlib import contextmanager
from pathlib import Path

from modules.archive_numbering import WorkflowError, valid_box, valid_condition, valid_year
from modules.submission_manager import CONFIRMED, SubmissionMixin, validate_form_record
from modules.box_batch_manager import BoxBatchMixin


class ArchiveService(BoxBatchMixin, SubmissionMixin):
    def __init__(self, connection_factory=None, submission_validator=None, *,
                 session_validator=None, document_validator=None):
        if connection_factory is None:
            from modules.db_manager import get_connection
            connection_factory = get_connection
        self.connection_factory = connection_factory
        self.submission_validator = submission_validator or validate_form_record
        from modules.workflow_validation import validate_original_record, validate_session_form
        self.session_validator = session_validator or validate_session_form
        self.document_validator = document_validator or validate_original_record

    @contextmanager
    def _transaction(self):
        with self.connection_factory(use_db=True) as conn:
            try:
                with conn.cursor() as cur:
                    cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                    yield cur
                conn.commit()
            except Exception as exc:
                conn.rollback()
                if type(exc).__module__.startswith(('pymysql', 'sqlite3')):
                    raise WorkflowError('Penyimpanan belum berhasil. Data sebelumnya tetap tersimpan. Muat ulang dan coba kembali; hubungi administrator jika berulang.') from exc
                raise

    def _user(self, cur, user_id):
        cur.execute('SELECT id,username,full_name,role,is_active,must_change_password,google_form_officer '
                    'FROM users WHERE id=%s', (int(user_id),))
        user = cur.fetchone()
        if not user or not user['is_active']:
            raise WorkflowError('Akun tidak aktif atau sesi login tidak berlaku.')
        if user.get('must_change_password'):
            raise WorkflowError('Ganti password sementara sebelum mengelola arsip.')
        return user

    def _session(self, cur, session_id, user, lock=True, admin_read=False):
        cur.execute('SELECT * FROM archive_sessions WHERE id=%s' + (' FOR UPDATE' if lock else ''),
                    (int(session_id),))
        session = cur.fetchone()
        if not session:
            raise WorkflowError('Sesi boks tidak ditemukan.')
        if session['assigned_user_id'] != user['id'] and not (admin_read and user['role']=='admin'):
            raise WorkflowError('Boks ini ditugaskan kepada petugas lain. Hubungi administrator untuk pengalihan.')
        return session

    def _locked_record(self, cur, record_id, user_id, allow_admin=False):
        user = self._user(cur, user_id)
        cur.execute('SELECT archive_session_id FROM arsip_siup WHERE id=%s', (int(record_id),))
        ref = cur.fetchone()
        if not ref or not ref['archive_session_id']:
            raise WorkflowError('Draft arsip tidak ditemukan dalam sesi boks.')
        session = self._session(cur, ref['archive_session_id'], user, admin_read=allow_admin)
        row = self._fetch_record(cur, record_id, lock=True)
        return user, session, row

    @staticmethod
    def _active(session):
        if session['status'] != 'ACTIVE':
            raise WorkflowError('Lanjutkan sesi yang dijeda sebelum mengubah arsip. Sesi selesai tidak dapat diubah.')
        if session.get('restore_review_required'):
            raise WorkflowError('Periksa status hasil pemulihan backup sebelum melanjutkan pekerjaan.')
        if session.get('submission_mode') == 'BOX_BATCH' and session.get('workflow_stage') != 'COLLECTING':
            raise WorkflowError('Data boks sudah dibekukan. Upload, koreksi, dan urutan tidak dapat diubah setelah finalisasi.')

    @staticmethod
    def _editable(row):
        if row['google_form_status'] in ('BATCH_READY', 'SUBMISSION_PENDING', 'FORM_OPENED', 'SUBMISSION_FAILED', 'AUTO_QUEUED', 'AUTO_SUBMITTING', 'AUTO_UNCERTAIN', CONFIRMED, 'DISCARDED'):
            raise WorkflowError('Data submission dikunci. Rekonsiliasi status Google Form sebelum mengubahnya.')

    @staticmethod
    def _fetch_record(cur, record_id, lock=False):
        cur.execute('SELECT * FROM arsip_siup WHERE id=%s' + (' FOR UPDATE' if lock else ''),
                    (int(record_id),))
        return cur.fetchone()

    @staticmethod
    def _update(cur, record_id, fields):
        # Keys are exclusively static dictionaries owned by this service.
        sql = ','.join(f'{key}=%s' for key in fields)
        cur.execute('UPDATE arsip_siup SET ' + sql + ',row_version=row_version+1,updated_at=CURRENT_TIMESTAMP WHERE id=%s',
                    (*fields.values(), record_id))

    @staticmethod
    def _audit(cur, user, action, target, detail=''):
        cur.execute('INSERT INTO audit_logs(user_id,username,action,target,detail) VALUES(%s,%s,%s,%s,%s)',
                    (user['id'], user['username'], action, target, detail))

    def start_session(self, user_id: int, box: str, year: str | int, estimated: int | None = None,
                      condition: str | None = None, reconciled_next: int | None = None) -> dict:
        box, year = valid_box(box), valid_year(year)
        condition = valid_condition(condition, optional=True)
        if estimated is not None and (not isinstance(estimated, int) or isinstance(estimated,bool) or estimated < 1):
            raise WorkflowError('Estimasi hardfile harus bilangan positif atau dikosongkan.')
        with self._transaction() as cur:
            user = self._user(cur, user_id)
            self.session_validator(user, box)
            # Serialize starts by the same officer; generated unique columns also guard cross-user races.
            cur.execute('SELECT id FROM users WHERE id=%s FOR UPDATE', (user_id,))
            cur.fetchone()
            cur.execute("SELECT id FROM archive_sessions WHERE status IN ('ACTIVE','PAUSED') "
                        'AND (box_number=%s OR assigned_user_id=%s) FOR UPDATE', (box,user_id))
            if cur.fetchone():
                raise WorkflowError('Boks atau petugas sudah mempunyai sesi aktif. Lanjutkan atau selesaikan sesi tersebut.')
            cur.execute('SELECT nomor_berkas FROM arsip_siup WHERE nomor_boks=%s '
                        'AND nomor_berkas IS NOT NULL GROUP BY nomor_berkas HAVING COUNT(*)>1', (box,))
            if cur.fetchone():
                raise WorkflowError('Nomor berkas lama duplikat. Rekonsiliasi administrator diperlukan.')
            cur.execute('SELECT COALESCE(MAX(nomor_berkas),0) AS max_no, COUNT(*) AS total '
                        'FROM arsip_siup WHERE nomor_boks=%s', (box,))
            history = cur.fetchone()
            number = 1
            if history['total']:
                if reconciled_next is None or not isinstance(reconciled_next,int) or reconciled_next <= history['max_no']:
                    raise WorkflowError('Boks sudah memiliki data. Periksa arsip dan tetapkan nomor berikutnya di atas nomor tersimpan.')
                number = reconciled_next
            elif reconciled_next is not None and (type(reconciled_next) is not int or reconciled_next != 1):
                raise WorkflowError('Boks baru dimulai dari nomor berkas 1. Nomor lanjutan hanya untuk boks yang sudah memiliki arsip.')
            cur.execute('INSERT INTO archive_sessions(box_number,assigned_user_id,default_year,default_quantity,'
                        'default_condition,estimated_document_count,status,next_file_number,submission_mode,workflow_stage) '
                        "VALUES(%s,%s,%s,1,%s,%s,'ACTIVE',%s,'BOX_BATCH','COLLECTING')", (box,user_id,year,condition,estimated,number))
            session_id = cur.lastrowid
            self._audit(cur,user,'BOX_STARTED',str(session_id),f'initial_sequence:{number}')
            return self._session(cur,session_id,user,lock=False)

    @staticmethod
    def _counts(cur, session):
        cur.execute("SELECT COALESCE(SUM(CASE WHEN google_form_status<>'DISCARDED' THEN 1 ELSE 0 END),0) AS total, "
                    "COALESCE(SUM(CASE WHEN google_form_status='SUBMISSION_CONFIRMED' THEN 1 ELSE 0 END),0) AS confirmed_count, "
                    "COALESCE(SUM(CASE WHEN google_form_status NOT IN ('SUBMISSION_CONFIRMED','DISCARDED') THEN 1 ELSE 0 END),0) AS pending_count "
                    'FROM arsip_siup WHERE archive_session_id=%s', (session['id'],))
        return {**session, **cur.fetchone()}

    def sessions(self, user_id: int, include_completed: bool = False) -> list[dict]:
        with self._transaction() as cur:
            self._user(cur,user_id)
            cur.execute('SELECT * FROM archive_sessions WHERE assigned_user_id=%s' +
                        ('' if include_completed else " AND status IN ('ACTIVE','PAUSED')") + ' ORDER BY id DESC', (user_id,))
            rows=cur.fetchall()
            return [self._counts(cur,row) for row in rows]

    def session(self, session_id: int, user_id: int) -> dict:
        with self._transaction() as cur:
            user=self._user(cur,user_id)
            return self._counts(cur,self._session(cur,session_id,user,lock=False,admin_read=True))

    def records(self, session_id: int, user_id: int) -> list[dict]:
        with self._transaction() as cur:
            user=self._user(cur,user_id)
            self._session(cur,session_id,user,lock=False,admin_read=True)
            cur.execute('SELECT * FROM arsip_siup WHERE archive_session_id=%s ORDER BY queue_order,id', (session_id,))
            return list(cur.fetchall())

    def create_draft(self, session_id: int, user_id: int, draft_id: str, folder: str = '',
                     document_hash: str = '', *, auto_process: bool = False) -> dict:
        try:
            draft_id=str(uuid.UUID(draft_id))
        except (ValueError,TypeError,AttributeError) as exc:
            raise WorkflowError('Identitas draft tidak valid.') from exc
        if document_hash and not re.fullmatch(r'[a-f0-9]{64}', document_hash):
            raise WorkflowError('Hash dokumen tidak valid.')
        with self._transaction() as cur:
            user=self._user(cur,user_id)
            session=self._session(cur,session_id,user)
            self._active(session)
            cur.execute('SELECT * FROM arsip_siup WHERE draft_id=%s FOR UPDATE', (draft_id,))
            existing=cur.fetchone()
            if existing:
                if existing['archive_session_id']!=session_id:
                    raise WorkflowError('Identitas draft sudah digunakan sesi lain.')
                return existing
            cur.execute('SELECT COALESCE(MAX(queue_order),0)+1 AS position FROM arsip_siup '
                        'WHERE archive_session_id=%s FOR UPDATE', (session_id,))
            position=cur.fetchone()['position']
            cur.execute('INSERT INTO arsip_siup(draft_id,archive_session_id,queue_order,user_id,petugas,'
                        'officer_form_mapping_snapshot,uraian_informasi,alamat,tahun,tingkat_perkembangan,'
                        'jumlah,nomor_boks,nomor_berkas,folder_arsip,file_sha256,verification_status,google_form_status) '
                        "VALUES(%s,%s,%s,%s,%s,%s,'','',%s,%s,1,%s,NULL,%s,%s,'PERLU_INPUT_MANUAL','DRAFT')",
                        (draft_id,session_id,position,user_id,user['full_name'],user.get('google_form_officer'),
                         session['default_year'],session['default_condition'] or 'BAIK',session['box_number'],
                         str(folder),document_hash or None))
            row_id=cur.lastrowid
            self._audit(cur,user,'DRAFT_CREATED',str(row_id))
            row = self._fetch_record(cur,row_id)
            if auto_process:
                # Intent and draft commit together; queue capacity never loses an upload.
                from modules.processing_requests import persist_request
                self.document_validator(row)
                persist_request(cur, row, user_id)
            return row

    def save_extraction(self, record_id: int, user_id: int, fields: dict, metadata: dict,
                        ocr_text: str = '') -> dict:
        with self._transaction() as cur:
            user,session,row=self._locked_record(cur,record_id,user_id)
            self._active(session)
            self._editable(row)
            company=fields.get('uraian_informasi') or fields.get('nama_perusahaan') or ''
            address=fields.get('alamat') or ''
            if not isinstance(company,str) or not isinstance(address,str):
                raise WorkflowError('Hasil ekstraksi tidak sesuai format.')
            raw=json.dumps(metadata.get('original_ai_output',fields),ensure_ascii=False)
            updates={'uraian_informasi':company[:10000], 'alamat':address[:10000],
                     'extraction_method':str(metadata.get('method','manual'))[:32],
                     'original_ai_output':raw, 'extraction_metadata':json.dumps(metadata,ensure_ascii=False), 'inference_duration':float(metadata.get('duration_seconds',0)),
                     'ocr_text':str(ocr_text), 'verification_status':'PERLU_DIPERIKSA',
                     'google_form_status':'EXTRACTED','verified_by':None,'verified_at':None}
            self._update(cur,row['id'],updates)
            self._audit(cur,user,'EXTRACTION_SAVED',str(row['id']))
            return self._fetch_record(cur,row['id'])

    def _corrections(self, record_id, user_id, company, address, year, condition, verified,
                     expected_version=None):
        year=valid_year(year)
        condition=valid_condition(condition)
        if not isinstance(company,str) or not isinstance(address,str):
            raise WorkflowError('Nama perusahaan dan alamat harus berupa teks.')
        company,address=company.strip(),address.strip()
        if len(company)>10000 or len(address)>10000 or (verified and (not company or not address)):
            raise WorkflowError('Nama perusahaan dan alamat wajib diisi untuk verifikasi, maksimal 10.000 karakter.')
        with self._transaction() as cur:
            user,session,row=self._locked_record(cur,record_id,user_id)
            self._active(session)
            self._editable(row)
            if expected_version is not None and (type(expected_version) is not int
                    or expected_version != row.get('row_version', 0)):
                raise WorkflowError('Data telah berubah pada tab lain atau selesai dibaca AI. '
                                    'Muat versi terbaru sebelum menyimpan; koreksi tab ini tetap ditampilkan.')
            if verified and row.get('file_sha256'):
                cur.execute("SELECT id FROM arsip_siup WHERE id<>%s AND file_sha256=%s "
                            "AND google_form_status<>'DISCARDED' LIMIT 1", (row['id'], row['file_sha256']))
                if cur.fetchone():
                    try:
                        review = json.loads(row.get('duplicate_review') or '{}')
                    except (TypeError, ValueError):
                        review = {}
                    if review.get('document_hash') != row['file_sha256'] or not review.get('reason'):
                        raise WorkflowError('File identik berpotensi duplikat. Catat alasan pengecualian '
                                            'setelah memeriksa hardfile sebelum validasi.')
            before = {key: row.get(key) for key in ('uraian_informasi', 'alamat', 'tahun', 'tingkat_perkembangan')}
            after = dict(zip(before, (company, address, year, condition)))
            if not verified and before == after:
                return row
            self._update(cur,row['id'],{**after,
                'tingkat_perkembangan':condition,'verification_status':'TERVERIFIKASI' if verified else 'PERLU_DIPERIKSA',
                'google_form_status':'VERIFIED' if verified else 'DRAFT','verified_by':user_id if verified else None})
            cur.execute("UPDATE processing_requests SET status='CANCELLED',failure_reason='Koreksi manusia dipertahankan' "
                        "WHERE record_id=%s AND status='WAITING'", (row['id'],))
            cur.execute('UPDATE arsip_siup SET verified_at=' +
                        ('CURRENT_TIMESTAMP' if verified else 'NULL') + ' WHERE id=%s',(row['id'],))
            self._audit(cur,user,'RECORD_VERIFIED' if verified else 'CORRECTIONS_SAVED',str(row['id']),
                        json.dumps({'before': before, 'after': after, 'source_version': row.get('row_version', 0)},
                                   ensure_ascii=False))
            return self._fetch_record(cur,row['id'])

    def save_corrections(self, record_id: int, user_id: int, company: str, address: str,
                         year: str, condition: str, *, expected_version: int | None = None) -> dict:
        return self._corrections(record_id,user_id,company,address,year,condition,False,expected_version)

    def verify_record(self, record_id: int, user_id: int, company: str, address: str,
                      year: str, condition: str, *, expected_version: int | None = None) -> dict:
        return self._corrections(record_id,user_id,company,address,year,condition,True,expected_version)

    def update_defaults(self, session_id: int, user_id: int, year: str, condition: str | None = None) -> dict:
        year,condition=valid_year(year),valid_condition(condition,optional=True)
        with self._transaction() as cur:
            user=self._user(cur,user_id)
            session=self._session(cur,session_id,user)
            self._active(session)
            cur.execute('UPDATE archive_sessions SET default_year=%s,default_condition=%s,updated_at=CURRENT_TIMESTAMP '
                        'WHERE id=%s',(year,condition,session_id))
            self._audit(cur,user,'SESSION_DEFAULTS_CHANGED',str(session_id))
            return self._session(cur,session_id,user,lock=False)

    def _set_status(self, session_id, user_id, expected, status):
        with self._transaction() as cur:
            user=self._user(cur,user_id)
            session=self._session(cur,session_id,user)
            if session['status'] not in expected:
                raise WorkflowError('Status sesi tidak sesuai untuk tindakan ini.')
            cur.execute('UPDATE archive_sessions SET status=%s,updated_at=CURRENT_TIMESTAMP WHERE id=%s',(status,session_id))
            self._audit(cur,user,'SESSION_'+status,str(session_id))
            return self._session(cur,session_id,user,lock=False)

    def pause_session(self, session_id: int, user_id: int) -> dict:
        return self._set_status(session_id,user_id,('ACTIVE','PAUSED'),'PAUSED')

    def resume_session(self, session_id: int, user_id: int) -> dict:
        return self._set_status(session_id,user_id,('ACTIVE','PAUSED'),'ACTIVE')

    def complete_session(self, session_id: int, user_id: int, physical_confirmed: bool = False) -> dict:
        if physical_confirmed is not True:
            raise WorkflowError('Konfirmasikan seluruh hardfile fisik telah selesai didata.')
        current = self.session(session_id, user_id)
        if current.get('submission_mode') == 'BOX_BATCH':
            return self.close_box_batch(session_id, user_id, physical_confirmed)
        if current.get('restore_review_required'):
            raise WorkflowError('Periksa hasil pemulihan sebelum menutup boks.')
        with self._transaction() as cur:
            user=self._user(cur,user_id)
            session=self._session(cur,session_id,user)
            if session['status']=='COMPLETED':
                return session
            cur.execute("SELECT COUNT(*) AS pending FROM arsip_siup WHERE archive_session_id=%s "
                        "AND google_form_status NOT IN ('SUBMISSION_CONFIRMED','DISCARDED')",(session_id,))
            if cur.fetchone()['pending']:
                raise WorkflowError('Selesaikan seluruh draft dan submission yang belum dikonfirmasi sebelum menutup boks.')
            cur.execute('SELECT nomor_berkas,COUNT(*) AS total FROM arsip_siup WHERE archive_session_id=%s AND nomor_berkas IS NOT NULL '
                        'GROUP BY nomor_berkas HAVING COUNT(*)>1',(session_id,))
            if cur.fetchone():
                raise WorkflowError('Konflik urutan berkas perlu direkonsiliasi.')
            cur.execute('SELECT COUNT(*) AS total,MIN(nomor_berkas) AS first_number,MAX(nomor_berkas) AS last_number '
                        "FROM arsip_siup WHERE archive_session_id=%s AND google_form_status='SUBMISSION_CONFIRMED'",
                        (session_id,))
            sequence=cur.fetchone()
            if sequence['total'] and (sequence['first_number'] is None or sequence['last_number'] is None
                    or sequence['last_number']-sequence['first_number']+1 != sequence['total']
                    or sequence['last_number']+1 != session['next_file_number']):
                raise WorkflowError('Urutan nomor berkas tidak konsisten. Rekonsiliasi administrator diperlukan.')
            cur.execute("UPDATE archive_sessions SET status='COMPLETED',completed_at=CURRENT_TIMESTAMP,"
                        'updated_at=CURRENT_TIMESTAMP WHERE id=%s',(session_id,))
            self._audit(cur,user,'BOX_COMPLETED',str(session_id))
            return self._counts(cur,self._session(cur,session_id,user,lock=False))

    def reassign_session(self, session_id: int, admin_user_id: int, new_user_id: int, reason: str) -> dict:
        if not str(reason).strip():
            raise WorkflowError('Alasan pengalihan petugas wajib dicatat.')
        with self._transaction() as cur:
            admin=self._user(cur,admin_user_id)
            if admin['role']!='admin':
                raise WorkflowError('Hanya administrator yang dapat mengalihkan sesi boks.')
            target=self._user(cur,new_user_id)
            session=self._session(cur,session_id,admin,admin_read=True)
            if session['status']=='COMPLETED':
                raise WorkflowError('Sesi selesai tidak dapat dialihkan.')
            if session.get('submission_mode') == 'BOX_BATCH' and session.get('workflow_stage') != 'COLLECTING':
                raise WorkflowError('Data boks yang dibekukan tidak dapat dialihkan. Selesaikan rekonsiliasi terlebih dahulu.')
            cur.execute("SELECT id FROM archive_sessions WHERE assigned_user_id=%s AND status IN ('ACTIVE','PAUSED') "
                        'AND id<>%s',(new_user_id,session_id))
            if cur.fetchone():
                raise WorkflowError('Petugas tujuan masih mempunyai sesi aktif lain.')
            cur.execute('SELECT id FROM arsip_siup WHERE archive_session_id=%s '
                        "AND google_form_status NOT IN ('SUBMISSION_CONFIRMED','DISCARDED') "
                        'AND provisional_file_number IS NOT NULL LIMIT 1 FOR UPDATE',(session_id,))
            if cur.fetchone():
                raise WorkflowError('Rekonsiliasi submission yang telah disiapkan sebelum mengalihkan petugas.')
            cur.execute('UPDATE arsip_siup SET user_id=%s,petugas=%s,officer_form_mapping_snapshot=%s,'
                        "verification_status='PERLU_DIPERIKSA',google_form_status='DRAFT',verified_by=NULL,verified_at=NULL,"
                        'updated_at=CURRENT_TIMESTAMP WHERE archive_session_id=%s '
                        "AND google_form_status NOT IN ('SUBMISSION_CONFIRMED','DISCARDED')",
                        (new_user_id,target['full_name'],target.get('google_form_officer'),session_id))
            cur.execute('UPDATE archive_sessions SET assigned_user_id=%s,updated_at=CURRENT_TIMESTAMP WHERE id=%s',
                        (new_user_id,session_id))
            self._audit(cur,admin,'SESSION_REASSIGNED',str(session_id),
                        f"from:{session['assigned_user_id']} to:{new_user_id}; {str(reason)[:500]}")
            return self._session(cur,session_id,target,lock=False)

    def reorder_queue(self, session_id: int, user_id: int, record_ids: list[int]) -> None:
        with self._transaction() as cur:
            user=self._user(cur,user_id)
            session=self._session(cur,session_id,user)
            self._active(session)
            cur.execute("SELECT id,provisional_file_number FROM arsip_siup WHERE archive_session_id=%s "
                        "AND google_form_status NOT IN ('SUBMISSION_CONFIRMED','DISCARDED') FOR UPDATE",(session_id,))
            rows=cur.fetchall()
            if len(record_ids)!=len(set(record_ids)) or set(record_ids)!={r['id'] for r in rows}:
                raise WorkflowError('Urutan antrean harus berisi seluruh draft yang belum selesai, masing-masing sekali.')
            if any(r['provisional_file_number'] is not None for r in rows):
                raise WorkflowError('Rekonsiliasi submission yang telah disiapkan sebelum mengubah urutan.')
            cur.execute('SELECT COALESCE(MAX(queue_order),0) AS position FROM arsip_siup '
                        "WHERE archive_session_id=%s AND google_form_status='SUBMISSION_CONFIRMED'",(session_id,))
            start=cur.fetchone()['position']
            for position,record_id in enumerate(record_ids,start+1):
                self._update(cur,record_id,{'queue_order':position})
            self._audit(cur,user,'QUEUE_REORDERED',str(session_id))

    def update_storage(self, record_id: int, user_id: int, folder: str) -> dict:
        from modules.storage_manager import STORAGE_ROOT
        root=Path(STORAGE_ROOT).resolve()
        path=Path(folder).resolve()
        if path==root or root not in path.parents or not path.is_dir():
            raise WorkflowError('Folder arsip harus berada di penyimpanan lokal yang sah.')
        with self._transaction() as cur:
            user,session,row=self._locked_record(cur,record_id,user_id,allow_admin=True)
            self._update(cur,row['id'],{'folder_arsip':str(path)})
            self._audit(cur,user,'STORAGE_RECONCILED',str(row['id']))
            return self._fetch_record(cur,row['id'])

    def discard_draft(self, record_id: int, user_id: int, reason: str) -> dict:
        """Retain cancelled new drafts for audit; never removes any database record."""
        if not str(reason).strip():
            raise WorkflowError('Isi alasan pembatalan draft.')
        with self._transaction() as cur:
            user, session, row = self._locked_record(cur, record_id, user_id)
            self._active(session)
            self._editable(row)
            if row['provisional_file_number'] is not None:
                raise WorkflowError('Rekonsiliasi submission sebelum membatalkan draft.')
            self._update(cur, row['id'], {'google_form_status':'DISCARDED','verification_status':'DIBATALKAN',
                                         'failure_reason':str(reason)[:1000]})
            self._audit(cur, user, 'DRAFT_DISCARDED', str(row['id']), str(reason)[:500])
            return self._fetch_record(cur, row['id'])

    def refresh_officer_mapping(self, record_id: int, user_id: int) -> dict:
        """Explicitly repair an unreserved draft after the administrator fixes mapping."""
        with self._transaction() as cur:
            user, session, row = self._locked_record(cur, record_id, user_id)
            self._active(session)
            self._editable(row)
            if row['provisional_file_number'] is not None:
                raise WorkflowError('Rekonsiliasi submission sebelum memperbarui mapping Petugas.')
            mapping=user.get('google_form_officer')
            if not mapping:
                raise WorkflowError('Mapping Petugas belum tersedia pada akun. Hubungi administrator.')
            self._update(cur,row['id'],{'officer_form_mapping_snapshot':mapping,
                'google_form_status':'DRAFT','verification_status':'PERLU_DIPERIKSA',
                'verified_by':None,'verified_at':None})
            self._audit(cur,user,'OFFICER_MAPPING_REFRESHED',str(row['id']))
            return self._fetch_record(cur,row['id'])

    def admin_sessions(self, admin_user_id: int) -> list[dict]:
        """Read assignments without impersonating inactive/temporary-password accounts."""
        with self._transaction() as cur:
            admin = self._user(cur, admin_user_id)
            if admin['role'] != 'admin':
                raise WorkflowError('Akses administrator diperlukan untuk melihat seluruh penugasan.')
            cur.execute("SELECT * FROM archive_sessions WHERE status IN ('ACTIVE','PAUSED') ORDER BY id DESC")
            return [self._counts(cur, row) for row in cur.fetchall()]

    def duplicate_hints(self, record_id: int, user_id: int) -> dict:
        """Warnings across boxes, without exposing another officer's archive data."""
        with self._transaction() as cur:
            _, _, row = self._locked_record(cur, record_id, user_id)
            exact = potential = 0
            if row.get('file_sha256'):
                cur.execute("SELECT COUNT(*) AS n FROM arsip_siup WHERE id<>%s AND file_sha256=%s AND google_form_status<>'DISCARDED'",
                            (row['id'], row['file_sha256']))
                exact = cur.fetchone()['n']
            if row.get('uraian_informasi') and row.get('alamat'):
                cur.execute("SELECT COUNT(*) AS n FROM arsip_siup WHERE id<>%s AND LOWER(TRIM(uraian_informasi))=%s "
                            "AND LOWER(TRIM(alamat))=%s AND tahun=%s AND google_form_status<>'DISCARDED'",
                            (row['id'], row['uraian_informasi'].strip().lower(), row['alamat'].strip().lower(), row['tahun']))
                potential = cur.fetchone()['n']
            return {'exact_files': int(exact), 'similar_metadata': int(potential)}

    def review_duplicate(self, record_id: int, user_id: int, reason: str, *, expected_version: int) -> dict:
        if not isinstance(reason, str) or not 8 <= len(reason.strip()) <= 1000:
            raise WorkflowError('Alasan pemeriksaan duplikat wajib 8–1000 karakter.')
        with self._transaction() as cur:
            user, session, row = self._locked_record(cur, record_id, user_id)
            self._active(session)
            self._editable(row)
            if type(expected_version) is not int or expected_version != row.get('row_version', 0):
                raise WorkflowError('Versi draft telah berubah; muat ulang sebelum memeriksa duplikat.')
            if not row.get('file_sha256'):
                raise WorkflowError('Hash original belum tersedia untuk pemeriksaan duplikat.')
            review = {'document_hash': row['file_sha256'], 'reason': reason.strip(), 'reviewed_by': user_id}
            self._update(cur, record_id, {'duplicate_review': json.dumps(review, ensure_ascii=False)})
            self._audit(cur, user, 'DUPLICATE_REVIEWED', str(record_id), json.dumps(review, ensure_ascii=False))
            return self._fetch_record(cur, record_id)
