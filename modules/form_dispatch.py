"""Durable Google Form outbox with sequential, fair box batches.

External calls run after commit. An ambiguous attempt is never replayed; frozen
provisional numbers survive reconciliation and official numbers wait for the box.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from types import SimpleNamespace
import uuid

from modules.archive_numbering import WorkflowError
from modules.archive_session_manager import ArchiveService
from modules.automatic_submission import canonical_payload

AUTO_STATES = ('AUTO_QUEUED', 'AUTO_SUBMITTING', 'AUTO_UNCERTAIN')
ACTIVE_JOBS = ('QUEUED', 'RUNNING', 'UNCERTAIN', 'SUBMITTED')
LOG = logging.getLogger('arsip_vision')


def configured_transport() -> str | None:
    transport = os.getenv('GOOGLE_FORM_AUTO_TRANSPORT', 'browser')
    if transport == 'browser':
        from modules.browser_submission import BrowserFormClient
        return transport if BrowserFormClient().available()['available'] else None
    if transport == 'apps_script':
        from modules.automatic_submission import AutoSubmissionSettings
        return transport if AutoSubmissionSettings.from_env().enabled else None
    return None


def client_for(transport):
    if transport == 'browser':
        from modules.browser_submission import BrowserFormClient
        return BrowserFormClient()
    if transport == 'apps_script':
        from modules.automatic_submission import AutomaticFormClient
        return AutomaticFormClient()
    raise WorkflowError('Transport pengiriman otomatis tidak dikenal.')


def snapshot_hash(record):
    """Receipt matching does not depend on later account or form-option edits."""
    from modules.google_form_handler import LABELS
    values = (record.get('officer_form_mapping_snapshot') or '', record.get('uraian_informasi') or '',
              record.get('alamat') or '', str(record.get('tahun') or ''), record.get('tingkat_perkembangan') or '',
              str(record.get('jumlah', 1)), str(record.get('nomor_boks') or ''),
              str(record.get('provisional_file_number') or record.get('nomor_berkas') or ''))
    payload = {label: value.strip() for label, value in zip(LABELS, values)}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _box_batch(session):
    return session.get('submission_mode', 'PER_RECORD') == 'BOX_BATCH'


def _can_send(session):
    if session.get('restore_review_required'):
        raise WorkflowError('Pemeriksaan hasil restore diperlukan sebelum pengiriman.')
    if session['status'] != 'ACTIVE':
        raise WorkflowError('Sesi boks belum aktif. Periksa penugasan dan status sebelum mengirim.')
    if _box_batch(session) and session.get('workflow_stage') not in ('SUBMITTING', 'RECONCILIATION'):
        raise WorkflowError('Pengiriman batch hanya boleh berjalan setelah data boks difinalisasi dan batch dimulai.')


class FormDispatch:
    def __init__(self, service=None, *, client_factory=None, transport=None):
        self.service = service or ArchiveService()
        self.client_factory = client_factory or client_for
        self.transport = transport

    @staticmethod
    def _job(cur, job_id, lock=True):
        cur.execute('SELECT * FROM form_submission_jobs WHERE id=%s' + (' FOR UPDATE' if lock else ''), (job_id,))
        return cur.fetchone()

    @staticmethod
    def _active_job(cur, record_id):
        cur.execute("SELECT * FROM form_submission_jobs WHERE record_id=%s AND status IN "
                    "('QUEUED','RUNNING','UNCERTAIN','SUBMITTED') FOR UPDATE", (record_id,))
        return cur.fetchone()

    def _system_record(self, cur, job):
        """Local bookkeeping for persisted attempts; never authorizes a new send."""
        cur.execute('SELECT id,username,full_name,role FROM users WHERE id=%s', (job['user_id'],))
        user = cur.fetchone()
        cur.execute('SELECT archive_session_id FROM arsip_siup WHERE id=%s', (job['record_id'],))
        ref = cur.fetchone()
        cur.execute('SELECT * FROM archive_sessions WHERE id=%s FOR UPDATE', (ref['archive_session_id'],))
        session = cur.fetchone()
        row = self.service._fetch_record(cur, job['record_id'], lock=True)
        return user, session, row

    def latest(self, record_id, user_id):
        with self.service._transaction() as cur:
            self.service._locked_record(cur, record_id, user_id, allow_admin=True)
            cur.execute("SELECT * FROM form_submission_jobs WHERE record_id=%s ORDER BY CASE WHEN status IN "
                        "('QUEUED','RUNNING','UNCERTAIN','SUBMITTED') THEN 0 ELSE 1 END,dispatch_sequence DESC LIMIT 1", (record_id,))
            return cur.fetchone()

    @staticmethod
    def _dispatch_actor(session, user, row=None):
        """Frozen officer identity survives an explicit, auditable admin takeover."""
        if session.get('assigned_user_id', user['id']) == user['id']:
            return user
        if user.get('role') != 'admin' or session.get('batch_dispatch_user_id') != user['id']:
            raise WorkflowError('Administrator harus mengambil alih batch secara tercatat sebelum mengirim.')
        if row is None:
            return user
        mapping = row.get('officer_form_mapping_snapshot')
        if not mapping:
            raise WorkflowError('Identitas historis Petugas belum lengkap. Jangan mengubah atau mengirim ulang data.')
        return {**user, 'google_form_officer': mapping}

    def _new_job(self, cur, row, user, transport):
        _, fingerprint = canonical_payload(row)
        key = str(uuid.uuid4())
        cur.execute('INSERT INTO form_submission_jobs(id,record_id,user_id,transport,payload_hash) VALUES(%s,%s,%s,%s,%s)',
                    (key, row['id'], user['id'], transport, fingerprint))
        self.service._update(cur, row['id'], {'google_form_status': 'AUTO_QUEUED', 'failure_reason': None})
        self.service._audit(cur, user, 'AUTO_FORM_QUEUED', str(row['id']), transport)
        return self._job(cur, key, False)

    def enqueue(self, record_id, user_id):
        """Compatibility for old PER_RECORD sessions, never for new box batches."""
        with self.service._transaction() as cur:
            _, session, _ = self.service._locked_record(cur, record_id, user_id)
            if _box_batch(session):
                raise WorkflowError('Finalisasi seluruh data boks, lalu mulai pengiriman batch dari sesi boks.')
        transport = self.transport or configured_transport()
        if not transport:
            raise WorkflowError('Pengiriman otomatis belum dikonfigurasi. Prefilled Google Form tetap dapat digunakan.')
        current = self.latest(record_id, user_id)
        if current and current['status'] in ACTIVE_JOBS:
            return current
        self.service.prepare_submission(record_id, user_id)
        with self.service._transaction() as cur:
            user, session, row = self.service._locked_record(cur, record_id, user_id)
            self.service._active(session)
            existing = self._active_job(cur, record_id)
            if existing:
                return existing
            if row['google_form_status'] != 'SUBMISSION_PENDING':
                raise WorkflowError('Submission manual atau belum pasti harus direkonsiliasi sebelum otomatisasi.')
            row = self.service._check_submission(cur, row, user)
            return self._new_job(cur, row, user, transport)

    def enqueue_box(self, session_id, user_id):
        """Start a frozen box once; duplicate requests preserve every attempt key."""
        return self._enqueue_box(session_id, user_id, retry=False)

    def retry_box(self, session_id, user_id):
        """Explicitly retry only records known not sent, never ambiguous attempts."""
        return self._enqueue_box(session_id, user_id, retry=True)

    def _enqueue_box(self, session_id, user_id, *, retry):
        transport = self.transport or configured_transport()
        if not transport:
            raise WorkflowError('Pengiriman batch belum tersedia. Data boks tetap tersimpan; periksa browser atau koneksi.')
        with self.service._transaction() as cur:
            user = self.service._user(cur, user_id)
            session = self.service._session(cur, session_id, user, admin_read=True)
            self._dispatch_actor(session, user)
            if session.get('restore_review_required'):
                raise WorkflowError('Periksa status pengiriman sesudah pemulihan sebelum memulai batch.')
            if not _box_batch(session) or session.get('workflow_stage') == 'COLLECTING':
                raise WorkflowError('Validasi seluruh hardfile dan finalisasi data boks sebelum memulai batch.')
            if session['status'] != 'ACTIVE' or session.get('workflow_stage') not in ('FINALIZED', 'SUBMITTING', 'RECONCILIATION'):
                raise WorkflowError('Sesi boks tidak sedang menunggu pengiriman batch.')
            cur.execute("SELECT * FROM arsip_siup WHERE archive_session_id=%s AND google_form_status<>'DISCARDED' ORDER BY queue_order,id FOR UPDATE", (session_id,))
            records = list(cur.fetchall())
            jobs, created, uncertain = [], False, False
            for row in records:
                if row['google_form_status'] == 'SUBMISSION_CONFIRMED':
                    continue
                existing = self._active_job(cur, row['id'])
                if existing:
                    jobs.append(existing)
                    uncertain = uncertain or existing['status'] == 'UNCERTAIN'
                    continue
                cur.execute("SELECT * FROM form_submission_jobs WHERE record_id=%s ORDER BY dispatch_sequence DESC LIMIT 1", (row['id'],))
                prior = cur.fetchone()
                if prior:
                    if prior['status'] != 'NOT_SENT':
                        raise WorkflowError('Status pengiriman belum pasti; jangan mengirim ulang tanpa rekonsiliasi.')
                    if not retry:
                        jobs.append(prior)
                        uncertain = True
                        continue
                if row['google_form_status'] not in ('BATCH_READY', 'SUBMISSION_FAILED') or (row['google_form_status'] == 'SUBMISSION_FAILED' and not prior):
                    raise WorkflowError('Ada record batch dengan status belum terselesaikan. Periksa rekonsiliasi terlebih dahulu.')
                if not row.get('provisional_file_number') or row['verification_status'] != 'TERVERIFIKASI':
                    raise WorkflowError('Nomor sementara atau data final batch belum valid.')
                row = self.service._check_submission(cur, row, self._dispatch_actor(session, user, row))
                jobs.append(self._new_job(cur, row, user, transport))
                created = True
            if created:
                stage = 'RECONCILIATION' if uncertain else 'SUBMITTING'
                cur.execute('UPDATE archive_sessions SET workflow_stage=%s,updated_at=NOW() WHERE id=%s', (stage, session_id))
                self.service._audit(cur, user, 'BOX_BATCH_RETRIED' if retry else 'BOX_BATCH_STARTED', str(session_id))
            return jobs

    def recover_expired(self):
        self._recover_failure()
        with self.service._transaction() as cur:
            cur.execute("SELECT id FROM form_submission_jobs WHERE status='RUNNING' AND lease_expires_at<NOW()")
            rows = list(cur.fetchall())
        for item in rows:
            self._record_result(item['id'], SimpleNamespace(status='UNCERTAIN', idempotency_key=item['id'], payload_hash='', remote_response_id=None))

    def _recover_failure(self):
        """Replay local bookkeeping after a crash, never the remote request."""
        with self.service._transaction() as cur:
            cur.execute(
                "SELECT j.id,j.status FROM form_submission_jobs j JOIN arsip_siup r ON r.id=j.record_id "
                "WHERE j.status IN ('UNCERTAIN','NOT_SENT') AND r.google_form_status IN ('AUTO_SUBMITTING','AUTO_QUEUED') "
                "AND NOT EXISTS(SELECT 1 FROM form_submission_jobs newer WHERE newer.record_id=j.record_id "
                "AND newer.dispatch_sequence>j.dispatch_sequence) "
                "ORDER BY j.finished_at,j.id LIMIT 20"
            )
            pending = list(cur.fetchall())
        for job in pending:
            self._apply_failure(job['id'], job['status'])
        return bool(pending)

    def claim(self):
        with self.service._transaction() as cur:
            cur.execute('SELECT id FROM form_dispatch_scheduler WHERE id=1 FOR UPDATE')
            cur.fetchone()
            cur.execute("SELECT id FROM form_submission_jobs WHERE status='RUNNING' LIMIT 1")
            if cur.fetchone():
                return None
            cur.execute("""SELECT j.* FROM form_submission_jobs j
                JOIN arsip_siup r ON r.id=j.record_id JOIN archive_sessions s ON s.id=r.archive_session_id
                WHERE j.status='QUEUED' AND s.restore_review_required=0 AND (s.submission_mode<>'BOX_BATCH' OR
                  (s.status='ACTIVE' AND s.workflow_stage IN ('SUBMITTING','RECONCILIATION') AND NOT EXISTS (
                    SELECT 1 FROM arsip_siup earlier WHERE earlier.archive_session_id=r.archive_session_id
                    AND earlier.google_form_status NOT IN ('SUBMISSION_CONFIRMED','DISCARDED')
                    AND (earlier.queue_order<r.queue_order OR (earlier.queue_order=r.queue_order AND earlier.id<r.id)))))
                ORDER BY COALESCE(s.last_batch_dispatch_at,'1970-01-01'),j.created_at,j.id LIMIT 1""")
            candidate = cur.fetchone()
            if not candidate:
                return None
            return self._claim_candidate(cur, candidate)

    def _claim_candidate(self, cur, candidate):
        try:
            user, session, row = self.service._locked_record(cur, candidate['record_id'], candidate['user_id'], allow_admin=True)
            job = self._job(cur, candidate['id'])
            if job['status'] != 'QUEUED':
                return None
            _can_send(session)
            row = self.service._check_submission(cur, row, self._dispatch_actor(session, user, row))
            if canonical_payload(row)[1] != job['payload_hash'] or row['google_form_status'] != 'AUTO_QUEUED':
                raise WorkflowError('Data pengiriman berubah.')
        except WorkflowError:
            _, session, _ = self._system_record(cur, candidate)
            cur.execute("UPDATE form_submission_jobs SET status='NOT_SENT',failure_reason='Data atau penugasan berubah sebelum dikirim.',finished_at=NOW() WHERE id=%s AND status='QUEUED'", (candidate['id'],))
            cur.execute("UPDATE arsip_siup SET google_form_status='SUBMISSION_FAILED',failure_reason='Data atau penugasan berubah; periksa sebelum retry.' WHERE id=%s AND google_form_status='AUTO_QUEUED'", (candidate['record_id'],))
            if _box_batch(session):
                self._set_reconciliation(cur, session['id'])
            return {'skipped': True, 'id': candidate['id']}
        cur.execute("UPDATE form_submission_jobs SET status='RUNNING',attempted_at=NOW(),lease_expires_at=DATE_ADD(NOW(),INTERVAL 10 MINUTE) WHERE id=%s", (job['id'],))
        self.service._update(cur, row['id'], {'google_form_status': 'AUTO_SUBMITTING'})
        if _box_batch(session):
            cur.execute('UPDATE archive_sessions SET last_batch_dispatch_at=NOW(6) WHERE id=%s', (session['id'],))
        return {**job, 'status': 'RUNNING', 'record': {**row, 'google_form_status': 'AUTO_SUBMITTING'}}

    @staticmethod
    def _set_reconciliation(cur, session_id):
        cur.execute("UPDATE archive_sessions SET workflow_stage='RECONCILIATION',updated_at=NOW() WHERE id=%s AND submission_mode='BOX_BATCH' AND workflow_stage IN ('SUBMITTING','RECONCILIATION')", (session_id,))

    def _record_result(self, job_id, result):
        with self.service._transaction() as cur:
            job = self._job(cur, job_id)
            if not job or job['status'] not in ('RUNNING', 'UNCERTAIN'):
                return
            status = 'UNCERTAIN'
            identity = getattr(result, 'idempotency_key', None) == job['id'] and getattr(result, 'payload_hash', None) == job['payload_hash']
            if result.status == 'SUBMITTED' and identity and (job['transport'] == 'browser' or getattr(result, 'remote_response_id', None)):
                status = 'SUBMITTED'
            elif identity and job['transport'] == 'browser' and result.status in ('NOT_SENT', 'REJECTED') and not getattr(result, 'attempted', True):
                status = 'NOT_SENT'
            method = 'BROWSER_CONFIRMED' if job['transport'] == 'browser' else 'APPS_SCRIPT_CONFIRMED'
            cur.execute('UPDATE form_submission_jobs SET status=%s,remote_response_id=%s,confirmation_method=%s,failure_reason=%s,finished_at=NOW() WHERE id=%s',
                        (status, getattr(result, 'remote_response_id', None) if status == 'SUBMITTED' else None,
                         method if status == 'SUBMITTED' else None,
                         None if status == 'SUBMITTED' else 'Pengiriman belum pasti; periksa sebelum retry.', job_id))
        if status != 'SUBMITTED':
            self._apply_failure(job_id, status)

    def _apply_failure(self, job_id, status):
        with self.service._transaction() as cur:
            ref = self._job(cur, job_id, False)
            if not ref:
                return
            user, session, row = self._system_record(cur, ref)
            job = self._job(cur, job_id)
            if job['status'] != status or row['google_form_status'] == 'SUBMISSION_CONFIRMED':
                return
            cur.execute('SELECT id FROM form_submission_jobs WHERE record_id=%s ORDER BY dispatch_sequence DESC LIMIT 1', (row['id'],))
            latest = cur.fetchone()
            if not latest or latest['id'] != job_id:
                return  # A historical failure cannot overwrite an explicitly retried attempt.
            self.service._update(cur, row['id'], {'google_form_status': 'SUBMISSION_FAILED' if status == 'NOT_SENT' else 'AUTO_UNCERTAIN',
                                               'failure_reason': 'Pengiriman belum pasti. Periksa status; sistem tidak mengirim ulang secara otomatis.'})
            if _box_batch(session):
                self._set_reconciliation(cur, session['id'])
            self.service._audit(cur, user, 'AUTO_FORM_' + status, str(row['id']))

    def finalize(self, job_id):
        with self.service._transaction() as cur:
            ref = self._job(cur, job_id, False)
            if not ref:
                return None
            user, session, row = self._system_record(cur, ref)
            job = self._job(cur, job_id)
            if job['status'] != 'SUBMITTED':
                raise WorkflowError('Belum ada konfirmasi penerimaan yang valid.')
            if snapshot_hash(row) != job['payload_hash']:
                raise WorkflowError('Data tidak cocok dengan bukti pengiriman. Rekonsiliasi administrator diperlukan.')
            if _box_batch(session):
                return self.service._batch_receipt(cur, session, row, method=job['confirmation_method'],
                    remote_response_id=job['remote_response_id'], confirmed_by=row.get('submission_confirmed_by') or user['id'])
            if row['google_form_status'] == 'SUBMISSION_CONFIRMED':
                return row
            number = session['next_file_number']
            if row['provisional_file_number'] != number or row['nomor_berkas'] is not None:
                raise WorkflowError('Nomor berkas konflik; bukti remote tersimpan, jangan kirim ulang.')
            self.service._update(cur, row['id'], {'nomor_berkas': number, 'google_form_status': 'SUBMISSION_CONFIRMED',
                'confirmation_method': job['confirmation_method'], 'remote_response_id': job['remote_response_id'],
                'submission_confirmed_by': row.get('submission_confirmed_by') or user['id'], 'failure_reason': None})
            cur.execute('UPDATE arsip_siup SET submission_confirmed_at=NOW() WHERE id=%s', (row['id'],))
            cur.execute('UPDATE archive_sessions SET next_file_number=%s,updated_at=NOW() WHERE id=%s', (number + 1, session['id']))
            self.service._audit(cur, user, 'SUBMISSION_CONFIRMED', str(row['id']), job['confirmation_method'])
            return self.service._fetch_record(cur, row['id'])

    def reconcile(self, record_id, user_id, outcome, reason):
        if outcome not in ('CONFIRMED', 'NOT_SENT') or len(str(reason).strip()) < 8:
            raise WorkflowError('Pilih hasil pemeriksaan dan isi alasan rekonsiliasi yang jelas.')
        with self.service._transaction() as cur:
            actor, session, row = self.service._locked_record(cur, record_id, user_id, allow_admin=True)
            cur.execute("SELECT * FROM form_submission_jobs WHERE record_id=%s AND status IN ('UNCERTAIN','SUBMITTED','NOT_SENT') ORDER BY CASE WHEN status IN ('UNCERTAIN','SUBMITTED') THEN 0 ELSE 1 END,dispatch_sequence DESC LIMIT 1 FOR UPDATE", (record_id,))
            job = cur.fetchone()
            if not job or row['google_form_status'] not in ('AUTO_UNCERTAIN', 'AUTO_SUBMITTING', 'SUBMISSION_FAILED'):
                raise WorkflowError('Antrean belum dapat direkonsiliasi. Tunggu worker selesai dan periksa statusnya.')
            if job['status'] == 'SUBMITTED' and outcome == 'NOT_SENT':
                raise WorkflowError('Bukti penerimaan sudah tersimpan. Jangan mengirim ulang; perbaiki nomor melalui administrator.')
            if outcome == 'CONFIRMED':
                self.service._update(cur, record_id, {'submission_confirmed_by': user_id})
                cur.execute("UPDATE form_submission_jobs SET status='SUBMITTED',confirmation_method=COALESCE(confirmation_method,'OFFICER_CONFIRMED'),failure_reason=NULL,finished_at=NOW() WHERE id=%s", (job['id'],))
            else:
                cur.execute("UPDATE form_submission_jobs SET status='NOT_SENT',failure_reason='Petugas memastikan belum terkirim.',finished_at=NOW() WHERE id=%s", (job['id'],))
                updates = {'google_form_status': 'BATCH_READY' if _box_batch(session) else 'VERIFIED', 'failure_reason': None}
                if not _box_batch(session):
                    updates['provisional_file_number'] = None
                self.service._update(cur, record_id, updates)
            self.service._audit(cur, actor, 'AUTO_FORM_RECONCILED', str(record_id), outcome + ': ' + str(reason)[:400])
        return self.finalize(job['id']) if outcome == 'CONFIRMED' else None

    def _mark_finalization_failure(self, job_id):
        with self.service._transaction() as cur:
            ref = self._job(cur, job_id, False)
            if not ref:
                return
            _, session, _ = self._system_record(cur, ref)
            job = self._job(cur, job_id)
            if job['status'] != 'SUBMITTED':
                return
            cur.execute("UPDATE form_submission_jobs SET failure_reason='Bukti penerimaan tersimpan; nomor perlu rekonsiliasi administrator.' WHERE id=%s", (job_id,))
            if _box_batch(session):
                self._set_reconciliation(cur, session['id'])

    def _recover_outputs(self):
        with self.service._transaction() as cur:
            cur.execute("SELECT id FROM archive_sessions WHERE submission_mode='BOX_BATCH' AND workflow_stage='FINALIZING' AND recap_failure IS NULL AND (recap_lease_expires_at IS NULL OR recap_lease_expires_at<NOW()) ORDER BY all_confirmed_at,id LIMIT 1")
            pending = cur.fetchone()
        if not pending:
            return False
        try:
            self.service.finish_box_outputs(pending['id'])
        except Exception as exc:
            LOG.warning('Rekap boks perlu pemulihan (%s)', type(exc).__name__)
        return True

    def _recover_receipt(self):
        with self.service._transaction() as cur:
            cur.execute("""SELECT j.id FROM form_submission_jobs j JOIN arsip_siup r ON r.id=j.record_id
                JOIN archive_sessions s ON s.id=r.archive_session_id
                WHERE j.status='SUBMITTED' AND j.failure_reason IS NULL AND
                 (r.google_form_status<>'SUBMISSION_CONFIRMED' OR
                  (s.submission_mode='BOX_BATCH' AND s.workflow_stage IN ('SUBMITTING','RECONCILIATION') AND NOT EXISTS (
                   SELECT 1 FROM arsip_siup pending WHERE pending.archive_session_id=s.id
                   AND pending.google_form_status NOT IN ('SUBMISSION_CONFIRMED','DISCARDED')))) LIMIT 1""")
            pending = cur.fetchone()
        if not pending:
            return False
        try:
            self.finalize(pending['id'])
        except WorkflowError:
            self._mark_finalization_failure(pending['id'])
            return False
        return True

    def _legacy_storage(self, final, user_id):
        if not final or final.get('submission_mode') == 'BOX_BATCH' or not final.get('nomor_berkas'):
            return
        with self.service._transaction() as cur:
            cur.execute('SELECT submission_mode FROM archive_sessions WHERE id=%s', (final['archive_session_id'],))
            if _box_batch(cur.fetchone()):
                return
        try:
            from modules.storage_manager import finalize_draft_documents
            folder = finalize_draft_documents(final['archive_session_id'], final['draft_id'], final['nomor_boks'], final['nomor_berkas'])
            self.service.update_storage(final['id'], user_id, str(folder))
        except Exception as exc:
            LOG.warning('Relokasi arsip perlu pemulihan (%s)', type(exc).__name__)

    def run_once(self):
        self.recover_expired()
        if self._recover_receipt() or self._recover_outputs():
            return True
        job = self.claim()
        if not job:
            return False
        if job.get('skipped'):
            return True
        try:
            result = self.client_factory(job['transport']).submit(job['record'], job['id'])
        except Exception:
            result = SimpleNamespace(status='UNCERTAIN', idempotency_key=job['id'], payload_hash=job['payload_hash'], remote_response_id=None)
        self._record_result(job['id'], result)
        with self.service._transaction() as cur:
            stored = self._job(cur, job['id'], False)
        if stored['status'] == 'SUBMITTED':
            try:
                final = self.finalize(job['id'])
            except WorkflowError:
                self._mark_finalization_failure(job['id'])
                return True
            self._legacy_storage(final, job['user_id'])
        return True
