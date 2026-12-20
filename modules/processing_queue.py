"""Bounded, persistent, fair local inference queue. No remote side effects.

Transactions are short. CPU/GPU work occurs after claim and before finish, never
while a MySQL transaction or row lock is held. Lease tokens fence late workers.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid

from modules.archive_numbering import WorkflowError
from modules.archive_session_manager import ArchiveService

ACTIVE = ('QUEUED', 'RUNNING')
TERMINAL = ('SUCCEEDED', 'FAILED', 'CANCELLED', 'STALE')


class QueueError(WorkflowError):
    """Safe capacity/queue message for an officer."""


def record_fingerprint(record: dict) -> str:
    keys = ('id', 'user_id', 'file_sha256', 'uraian_informasi', 'alamat', 'tahun',
            'tingkat_perkembangan', 'google_form_status', 'verification_status',
            'verified_by', 'verified_at', 'updated_at')
    payload = {key: record.get(key) for key in keys}
    # A newly migrated row starts at zero: retain the pre-upgrade queue hash.
    # Every subsequent mutation increments the version, including same-second edits.
    if record.get('row_version'):
        payload = {**payload, 'row_version': record['row_version']}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def validate_options(options: dict | None) -> dict:
    values = dict(options or {})
    if set(values) - {'pages', 'rotation', 'deskew', 'crop'}:
        raise QueueError('Pengaturan pembacaan tidak dikenal.')
    if values.get('rotation', 0) not in (0, 90, 180, 270):
        raise QueueError('Rotasi pembacaan tidak valid.')
    crop = values.get('crop', 0)
    if not isinstance(crop, (int, float)) or isinstance(crop, bool) or not 0 <= crop <= 25:
        raise QueueError('Crop pembacaan harus antara 0–25 persen.')
    pages = values.get('pages')
    if pages is not None and (not isinstance(pages, list) or not pages or len(pages) > 100
                             or any(type(page) is not int or page < 0 for page in pages)
                             or len(set(pages)) != len(pages)):
        raise QueueError('Daftar halaman pembacaan tidak valid.')
    if 'deskew' in values and not isinstance(values['deskew'], bool):
        raise QueueError('Pengaturan deskew tidak valid.')
    return values


class ProcessingQueue:
    def __init__(self, connection_factory=None, *, max_pending=None, max_per_user=None,
                 max_running=None, lease_seconds=None):
        self.service = ArchiveService(connection_factory)
        self.max_pending = int(max_pending if max_pending is not None else os.getenv('PROCESSING_MAX_PENDING', '120'))
        self.max_per_user = int(max_per_user if max_per_user is not None else os.getenv('PROCESSING_MAX_PER_USER', '4'))
        self.max_running = int(max_running if max_running is not None else os.getenv('PROCESSING_WORKERS', '1'))
        self.lease_seconds = int(lease_seconds if lease_seconds is not None else os.getenv('PROCESSING_LEASE_SECONDS', '600'))
        if not 1 <= self.max_pending <= 10000 or not 1 <= self.max_per_user <= self.max_pending:
            raise ValueError('Kapasitas antrean tidak valid.')
        if not 1 <= self.max_running <= 8 or not 60 <= self.lease_seconds <= 3600:
            raise ValueError('Kapasitas worker/lease tidak valid.')

    @staticmethod
    def _scheduler(cur):
        cur.execute('SELECT claim_sequence FROM processing_scheduler WHERE id=1 FOR UPDATE')
        row = cur.fetchone()
        if not row:
            raise QueueError('Antrean belum siap. Administrator perlu menjalankan migrasi database.')
        return row['claim_sequence']

    @staticmethod
    def _get(cur, job_id, lock=False):
        cur.execute('SELECT *,(lease_expires_at>=NOW()) AS lease_valid FROM processing_jobs WHERE id=%s' + (' FOR UPDATE' if lock else ''), (job_id,))
        return cur.fetchone()

    def enqueue(self, record_id: int, user_id: int, mode=None, preprocess_mode='normal', options=None) -> dict:
        if mode is None:
            mode = 'ocr'
        if mode != 'ocr':
            raise QueueError('Pembacaan hanya menggunakan OCR + Gemma lokal.')
        if preprocess_mode not in ('normal', 'faded', 'dark', 'yellowed', 'manual', 'adaptive', 'otsu', 'clahe', 'original'):
            raise QueueError('Mode prapemrosesan tidak dikenal.')
        options = validate_options(options)
        with self.service._transaction() as cur:
            self._scheduler(cur)
            user, session, record = self.service._locked_record(cur, record_id, user_id)
            self.service._active(session)
            self.service._editable(record)
            cur.execute("SELECT * FROM processing_jobs WHERE record_id=%s AND status IN ('QUEUED','RUNNING') FOR UPDATE", (record_id,))
            existing = cur.fetchone()
            if existing and existing['user_id'] == user_id:
                return existing  # Repeated click does not enqueue another inference.
            if existing:
                cur.execute("UPDATE processing_jobs SET status='CANCELLED',finished_at=NOW(6),failure_reason='Penugasan petugas berubah' WHERE id=%s", (existing['id'],))
            cur.execute("SELECT COUNT(*) AS total FROM processing_jobs WHERE status IN ('QUEUED','RUNNING')")
            if cur.fetchone()['total'] >= self.max_pending:
                raise QueueError('Antrean pembacaan sedang penuh. Draft tetap tersimpan; coba kembali setelah beberapa pekerjaan selesai.')
            cur.execute("SELECT COUNT(*) AS total FROM processing_jobs WHERE user_id=%s AND status IN ('QUEUED','RUNNING')", (user_id,))
            if cur.fetchone()['total'] >= self.max_per_user:
                raise QueueError('Batas antrean akun tercapai. Tunggu pekerjaan sebelumnya; Anda tetap dapat memverifikasi data lain.')
            cur.execute('INSERT IGNORE INTO processing_users(user_id) VALUES(%s)', (user_id,))
            cur.execute('INSERT INTO processing_jobs(record_id,user_id,mode,preprocessing,options_json,source_fingerprint) VALUES(%s,%s,%s,%s,%s,%s)',
                        (record_id, user_id, mode, preprocess_mode, json.dumps(options), record_fingerprint(record)))
            job_id = cur.lastrowid
            self.service._audit(cur, user, 'PROCESSING_ENQUEUED', str(record_id))
            return self._get(cur, job_id)

    def latest(self, record_id: int, user_id: int) -> dict | None:
        # Polling never fetches OCR text, images or original AI output.
        with self.service._transaction() as cur:
            user = self.service._user(cur, user_id)
            cur.execute('SELECT s.assigned_user_id FROM arsip_siup a JOIN archive_sessions s ON s.id=a.archive_session_id WHERE a.id=%s', (record_id,))
            owner = cur.fetchone()
            if not owner or (owner['assigned_user_id'] != user_id and user['role'] != 'admin'):
                raise QueueError('Draft ini ditugaskan kepada petugas lain.')
            cur.execute("SELECT record_id,status FROM processing_requests WHERE record_id=%s AND status='WAITING'", (record_id,))
            deferred = cur.fetchone()
            if deferred:
                return {'id': f'request:{record_id}', 'record_id': record_id, 'status': 'DEFERRED'}
            cur.execute('SELECT id,record_id,user_id,status,mode,preprocessing,attempts,queued_at,started_at,finished_at,failure_reason,duration_seconds, '
                        'TIMESTAMPDIFF(SECOND,queued_at,NOW()) AS waiting_seconds '
                        'FROM processing_jobs WHERE record_id=%s ORDER BY id DESC LIMIT 1', (record_id,))
            job = cur.fetchone()
            if job and job['status'] in ACTIVE:
                cur.execute("SELECT COUNT(*) AS pending FROM processing_jobs WHERE status='QUEUED'")
                job = {**job, 'global_pending': cur.fetchone()['pending']}
                cur.execute('SELECT COUNT(*) AS live FROM processing_workers WHERE last_seen>=DATE_SUB(NOW(),INTERVAL 60 SECOND)')
                job = {**job, 'worker_online': bool(cur.fetchone()['live'])}
            return job

    def request(self, record_id: int, user_id: int) -> dict:
        """Persist an idempotent automatic read intent even when the queue is full."""
        from modules.processing_requests import persist_request
        with self.service._transaction() as cur:
            self._scheduler(cur)
            _, session, row = self.service._locked_record(cur, record_id, user_id)
            self.service._active(session)
            self.service._editable(row)
            persist_request(cur, row, user_id)
            self._promote_requests(cur)
        return {'record_id': record_id, 'status': 'DEFERRED'}

    def _promote_requests(self, cur) -> int:
        """Move bounded waiting intents fairly, under the existing scheduler lock."""
        cur.execute("SELECT COUNT(*) AS n FROM processing_jobs WHERE status IN ('QUEUED','RUNNING')")
        space = min(32, max(0, self.max_pending - cur.fetchone()['n']))
        if not space:
            return 0
        # Read candidates without holding request-row locks before parent-session locks.
        cur.execute("SELECT r.*,ROW_NUMBER() OVER (PARTITION BY r.user_id ORDER BY r.requested_at,r.record_id) AS user_position "
                    "FROM processing_requests r JOIN users u ON u.id=r.user_id "
                    "JOIN arsip_siup a ON a.id=r.record_id JOIN archive_sessions s ON s.id=a.archive_session_id "
                    "LEFT JOIN processing_users f ON f.user_id=r.user_id "
                    "WHERE r.status='WAITING' AND s.status='ACTIVE' AND s.restore_review_required=0 "
                    "ORDER BY user_position,COALESCE(f.last_claimed,0),r.requested_at,r.record_id LIMIT 128")
        candidates = list(cur.fetchall())
        moved = 0
        for request in candidates:
            if moved >= space:
                break
            record_id, user_id = request['record_id'], request['user_id']
            try:
                _, session, row = self.service._locked_record(cur, record_id, user_id)
                self.service._active(session)
                self.service._editable(row)
                if record_fingerprint(row) != request['source_fingerprint']:
                    raise QueueError('Koreksi manusia dipertahankan.')
            except WorkflowError:
                cur.execute("UPDATE processing_requests SET status='CANCELLED',failure_reason='Data atau penugasan berubah' "
                            'WHERE record_id=%s', (record_id,))
                continue
            cur.execute("SELECT id FROM processing_jobs WHERE record_id=%s AND status IN ('QUEUED','RUNNING')", (record_id,))
            existing = cur.fetchone()
            if existing:
                job_id = existing['id']
            else:
                cur.execute("SELECT COUNT(*) AS n FROM processing_jobs WHERE user_id=%s AND status IN ('QUEUED','RUNNING')", (user_id,))
                if cur.fetchone()['n'] >= self.max_per_user:
                    continue
                cur.execute('INSERT IGNORE INTO processing_users(user_id) VALUES(%s)', (user_id,))
                cur.execute('INSERT INTO processing_jobs(record_id,user_id,mode,preprocessing,options_json,source_fingerprint,queued_at) '
                            "VALUES(%s,%s,'ocr',%s,%s,%s,%s)",
                            (record_id, user_id, request['preprocessing'], request['options_json'],
                             request['source_fingerprint'], request['requested_at']))
                job_id = cur.lastrowid
                moved += 1
            cur.execute("UPDATE processing_requests SET status='ENQUEUED',scheduled_at=NOW(6),job_id=%s WHERE record_id=%s",
                        (job_id, record_id))
        return moved

    def worker_ping(self, worker_id: str) -> None:
        with self.service._transaction() as cur:
            cur.execute('INSERT INTO processing_workers(worker_id,last_seen) VALUES(%s,NOW()) '
                        'ON DUPLICATE KEY UPDATE last_seen=NOW()', (worker_id,))


    def cancel(self, job_id: int, user_id: int) -> dict:
        with self.service._transaction() as cur:
            self._scheduler(cur)
            job = self._get(cur, job_id)
            if not job:
                raise QueueError('Pekerjaan pembacaan tidak ditemukan.')
            user, _, _ = self.service._locked_record(cur, job['record_id'], user_id)
            if job['status'] in ACTIVE:
                cur.execute("UPDATE processing_jobs SET status='CANCELLED',finished_at=NOW(6),lease_token=NULL WHERE id=%s", (job_id,))
                self.service._audit(cur, user, 'PROCESSING_CANCELLED', str(job['record_id']))
            return self._get(cur, job_id)

    def claim(self, worker_id: str, record_ids: list[int] | None = None) -> dict | None:
        if not worker_id or len(worker_id) > 100:
            raise QueueError('Identitas worker tidak valid.')
        if record_ids is not None and (not record_ids or any(type(i) is not int or i < 1 for i in record_ids)):
            raise QueueError('Scope pekerjaan worker tidak valid.')
        with self.service._transaction() as cur:
            sequence = self._scheduler(cur)
            cur.execute("UPDATE processing_jobs SET status=IF(attempts<max_attempts,'QUEUED','FAILED'),"
                        "failure_reason='Worker terputus; lease kedaluwarsa',worker_id=NULL,lease_token=NULL,lease_expires_at=NULL "
                        "WHERE status='RUNNING' AND lease_expires_at<NOW()")
            self._promote_requests(cur)
            cur.execute("UPDATE processing_jobs j JOIN arsip_siup a ON a.id=j.record_id JOIN archive_sessions s ON s.id=a.archive_session_id "
                        "JOIN users u ON u.id=j.user_id SET j.status='STALE',j.finished_at=NOW(6),j.failure_reason='Dokumen atau penugasan berubah' "
                        "WHERE j.status='QUEUED' AND (s.assigned_user_id<>j.user_id OR s.status='COMPLETED' OR u.is_active=0 OR u.must_change_password=1 "
                        "OR a.google_form_status NOT IN ('DRAFT','EXTRACTED','VERIFIED'))")
            cur.execute("SELECT COUNT(*) AS total FROM processing_jobs WHERE status='RUNNING'")
            if cur.fetchone()['total'] >= self.max_running:
                return None
            scope = ('AND j.record_id IN (' + ','.join(['%s'] * len(record_ids)) + ') ') if record_ids else ''
            cur.execute("SELECT j.id FROM processing_jobs j JOIN processing_users f ON f.user_id=j.user_id "
                        "JOIN arsip_siup a ON a.id=j.record_id JOIN archive_sessions s ON s.id=a.archive_session_id "
                        "WHERE j.status='QUEUED' AND s.status='ACTIVE' "
                        "AND NOT EXISTS(SELECT 1 FROM processing_jobs r WHERE r.user_id=j.user_id AND r.status='RUNNING') "
                        + scope + "ORDER BY f.last_claimed ASC,j.queued_at ASC,j.id ASC LIMIT 1", tuple(record_ids or ()))
            candidate = cur.fetchone()
            if not candidate:
                return None
            token = str(uuid.uuid4())
            # Old queued/recovered jobs retain their ID/order but follow the current OCR-only pipeline.
            cur.execute("UPDATE processing_jobs SET status='RUNNING',mode='ocr',attempts=attempts+1,worker_id=%s,lease_token=%s,"
                        "lease_expires_at=DATE_ADD(NOW(),INTERVAL %s SECOND),started_at=COALESCE(started_at,NOW(6)) WHERE id=%s",
                        (worker_id, token, self.lease_seconds, candidate['id']))
            job = self._get(cur, candidate['id'])
            cur.execute('UPDATE processing_users SET last_claimed=%s WHERE user_id=%s', (sequence + 1, job['user_id']))
            cur.execute('UPDATE processing_scheduler SET claim_sequence=%s WHERE id=1', (sequence + 1,))
            return job

    def heartbeat(self, job_id: int, lease_token: str) -> bool:
        with self.service._transaction() as cur:
            cur.execute("UPDATE processing_jobs SET lease_expires_at=DATE_ADD(NOW(),INTERVAL %s SECOND) "
                        "WHERE id=%s AND status='RUNNING' AND lease_token=%s AND lease_expires_at>=NOW()", (self.lease_seconds, job_id, lease_token))
            cur.execute("SELECT id FROM processing_jobs WHERE id=%s AND status='RUNNING' AND lease_token=%s AND lease_expires_at>=NOW()", (job_id, lease_token))
            return cur.fetchone() is not None

    def context(self, job_id: int, lease_token: str) -> dict | None:
        """Read original record only for a currently leased worker."""
        with self.service._transaction() as cur:
            cur.execute("SELECT a.* FROM arsip_siup a JOIN processing_jobs j ON j.record_id=a.id "
                        "WHERE j.id=%s AND j.status='RUNNING' AND j.lease_token=%s AND j.lease_expires_at>=NOW()", (job_id, lease_token))
            return cur.fetchone()

    def finish(self, job_id: int, lease_token: str, fields: dict, metadata: dict, ocr_text='') -> str:
        with self.service._transaction() as cur:
            self._scheduler(cur)
            job = self._get(cur, job_id)
            if not job or job['status'] != 'RUNNING' or job['lease_token'] != lease_token or not job.get('lease_valid'):
                return 'STALE'
            try:
                user, session, record = self.service._locked_record(cur, job['record_id'], job['user_id'])
                self.service._active(session)
                self.service._editable(record)
                unchanged = record_fingerprint(record) == job['source_fingerprint']
            except WorkflowError:
                unchanged = False
            state = 'SUCCEEDED' if unchanged else 'STALE'
            if unchanged:
                company = fields.get('uraian_informasi') or fields.get('nama_perusahaan') or ''
                address = fields.get('alamat') or ''
                if not isinstance(company, str) or not isinstance(address, str):
                    raise QueueError('Hasil pembacaan tidak sesuai format.')
                quality = ('COMPLETE' if company and address else 'PARTIAL' if company or address else 'EMPTY')
                metadata = {**metadata, 'extraction_quality': metadata.get('extraction_quality', quality)}
                self.service._update(cur, record['id'], {
                    'uraian_informasi': company[:10000], 'alamat': address[:10000],
                    'extraction_method': str(metadata.get('method', 'manual'))[:32],
                    'original_ai_output': json.dumps(metadata.get('original_ai_output', fields), ensure_ascii=False),
                    'extraction_metadata': json.dumps(metadata, ensure_ascii=False),
                    'inference_duration': float(metadata.get('duration_seconds', 0)), 'ocr_text': str(ocr_text),
                    'verification_status': 'PERLU_DIPERIKSA' if company or address else 'PERLU_INPUT_MANUAL', 'google_form_status': 'EXTRACTED',
                    'verified_by': None, 'verified_at': None})
                self.service._audit(cur, user, 'QUEUED_EXTRACTION_SAVED', str(record['id']))
            cur.execute('UPDATE processing_jobs SET status=%s,finished_at=NOW(6),lease_token=NULL,lease_expires_at=NULL,'
                        'duration_seconds=%s,failure_reason=%s WHERE id=%s',
                        (state, float(metadata.get('duration_seconds', 0)), None if unchanged else 'Hasil tidak diterapkan karena data atau penugasan telah berubah', job_id))
            return state

    def fail(self, job_id: int, lease_token: str, reason='Pembacaan belum berhasil; proses ulang atau isi manual.', retryable=False) -> str:
        # Never store a third-party exception/document fragment in a status message.
        safe_reason = 'Pembacaan lokal belum berhasil. Periksa layanan dan proses ulang, atau isi secara manual.'
        with self.service._transaction() as cur:
            self._scheduler(cur)
            job = self._get(cur, job_id)
            if not job or job['status'] != 'RUNNING' or job['lease_token'] != lease_token or not job.get('lease_valid'):
                return 'STALE'
            state = 'QUEUED' if retryable and job['attempts'] < job['max_attempts'] else 'FAILED'
            cur.execute('UPDATE processing_jobs SET status=%s,failure_reason=%s,lease_token=NULL,lease_expires_at=NULL,finished_at=NOW(6) WHERE id=%s',
                        (state, safe_reason, job_id))
            return state
