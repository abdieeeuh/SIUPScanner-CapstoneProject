"""Submission state transitions sharing ArchiveService's locked transactions."""
from __future__ import annotations

from modules.archive_numbering import WorkflowError

CONFIRMED = 'SUBMISSION_CONFIRMED'
UNRESOLVED = ('DRAFT', 'EXTRACTED', 'VERIFIED', 'SUBMISSION_PENDING',
              'FORM_OPENED', 'SUBMISSION_FAILED')


def validate_form_record(record: dict) -> None:
    from modules.google_form_handler import form_mapping, validate_record
    form_mapping()
    validate_record(record)


class SubmissionMixin:
    @staticmethod
    def _legacy_submission(session):
        if session.get('restore_review_required'):
            raise WorkflowError('Periksa status hasil pemulihan sebelum melanjutkan pengiriman.')
        if session.get('submission_mode', 'PER_RECORD') == 'BOX_BATCH':
            raise WorkflowError('Gunakan finalisasi dan rekonsiliasi batch boks. Pengiriman per hardfile tidak tersedia untuk sesi ini.')

    def _check_submission(self, cur, row, user):
        current_mapping = user.get('google_form_officer')
        if not current_mapping:
            raise WorkflowError('Mapping Petugas pada akun belum tersedia. Hubungi administrator.')
        if row.get('officer_form_mapping_snapshot') and row['officer_form_mapping_snapshot'] != current_mapping:
            raise WorkflowError('Mapping akun telah berubah. Rekonsiliasi submission bila perlu, lalu perbarui mapping draft dan verifikasi ulang.')
        mapping = row.get('officer_form_mapping_snapshot') or current_mapping
        if not mapping:
            raise WorkflowError('Mapping Petugas Google Form belum tersedia. Hubungi administrator.')
        if not row.get('officer_form_mapping_snapshot'):
            cur.execute('UPDATE arsip_siup SET officer_form_mapping_snapshot=%s WHERE id=%s',
                        (mapping, row['id']))
        result = {**row, 'officer_form_mapping_snapshot': mapping}
        try:
            self.submission_validator(result)
        except ValueError as exc:
            raise WorkflowError(str(exc)) from exc
        return result

    def prepare_submission(self, record_id: int, user_id: int) -> dict:
        with self._transaction() as cur:
            user, session, row = self._locked_record(cur, record_id, user_id)
            self._legacy_submission(session)
            if row['google_form_status'] == CONFIRMED:
                return row
            if row['google_form_status'] in ('AUTO_QUEUED','AUTO_SUBMITTING','AUTO_UNCERTAIN'):
                raise WorkflowError('Pengiriman otomatis sedang berjalan atau belum pasti. Jangan membuka pengiriman lain.')
            if row['verification_status'] != 'TERVERIFIKASI':
                raise WorkflowError('Verifikasi data sebelum membuka Google Form.')
            self._active(session)
            current = session['next_file_number']
            if row.get('provisional_file_number') not in (None, current):
                raise WorkflowError('Konflik nomor berkas; administrator perlu melakukan rekonsiliasi.')
            candidate = {**row, 'provisional_file_number': current}
            checked = self._check_submission(cur, candidate, user)
            row = {**row, 'officer_form_mapping_snapshot': checked['officer_form_mapping_snapshot']}
            cur.execute('SELECT id FROM arsip_siup WHERE archive_session_id=%s '
                        "AND google_form_status NOT IN ('SUBMISSION_CONFIRMED','DISCARDED') ORDER BY queue_order,id LIMIT 1 FOR UPDATE",
                        (session['id'],))
            if cur.fetchone()['id'] != row['id']:
                raise WorkflowError('Selesaikan hardfile sebelumnya sesuai urutan antrean.')
            cur.execute('SELECT id FROM arsip_siup WHERE archive_session_id=%s '
                        "AND provisional_file_number IS NOT NULL AND google_form_status NOT IN ('SUBMISSION_CONFIRMED','DISCARDED') "
                        'AND id <> %s LIMIT 1 FOR UPDATE', (session['id'], row['id']))
            if cur.fetchone():
                raise WorkflowError('Nomor berkas masih digunakan submission yang belum terselesaikan.')
            # A repeated prepare must preserve FORM_OPENED, evidence of uncertainty.
            status = 'FORM_OPENED' if row['google_form_status'] == 'FORM_OPENED' else 'SUBMISSION_PENDING'
            self._update(cur, row['id'], {'provisional_file_number': current,
                                         'google_form_status': status, 'failure_reason': None})
            self._audit(cur, user, 'FORM_PREPARED', str(row['id']))
            return self._fetch_record(cur, row['id'])

    def mark_form_opened(self, record_id: int, user_id: int) -> dict:
        """Records officer's intent to review a prefilled form, never remote success."""
        with self._transaction() as cur:
            user, session, row = self._locked_record(cur, record_id, user_id)
            self._legacy_submission(session)
            if row['google_form_status'] == CONFIRMED:
                return row
            self._active(session)
            if row['google_form_status'] not in ('SUBMISSION_PENDING', 'FORM_OPENED'):
                raise WorkflowError('Siapkan Google Form sebelum mencatat pembukaannya.')
            cur.execute("UPDATE arsip_siup SET google_form_status='FORM_OPENED', "
                        'google_form_opened_at=COALESCE(google_form_opened_at,CURRENT_TIMESTAMP), '
                        'updated_at=CURRENT_TIMESTAMP WHERE id=%s', (row['id'],))
            self._audit(cur, user, 'FORM_OPENED', str(row['id']))
            return self._fetch_record(cur, row['id'])

    def fail_submission(self, record_id: int, user_id: int, reason: str) -> dict:
        with self._transaction() as cur:
            user, session, row = self._locked_record(cur, record_id, user_id)
            self._legacy_submission(session)
            self._active(session)
            if row['google_form_status'] not in ('SUBMISSION_PENDING', 'FORM_OPENED', 'SUBMISSION_FAILED'):
                raise WorkflowError('Submission ini tidak dapat ditandai gagal.')
            self._update(cur, row['id'], {'google_form_status':'SUBMISSION_FAILED',
                                         'failure_reason':str(reason).strip()[:1000]})
            self._audit(cur, user, 'FORM_FAILED', str(row['id']))
            return self._fetch_record(cur, row['id'])

    def confirm_submission(self, record_id: int, user_id: int) -> dict:
        """Finalize exactly once under the session lock; no external request is sent."""
        with self._transaction() as cur:
            user, session, row = self._locked_record(cur, record_id, user_id)
            self._legacy_submission(session)
            if row['google_form_status'] == CONFIRMED:
                return row
            self._active(session)
            if row['google_form_status'] != 'FORM_OPENED':
                raise WorkflowError('Pastikan form telah dibuka dan dikirim. Periksa submission yang belum pasti sebelum retry.')
            row = self._check_submission(cur, row, user)
            number = session['next_file_number']
            if row['provisional_file_number'] != number or row['nomor_berkas'] is not None:
                raise WorkflowError('Nomor berkas tidak konsisten. Hubungi administrator.')
            cur.execute('SELECT id FROM arsip_siup WHERE nomor_boks=%s AND nomor_berkas=%s LIMIT 1 FOR UPDATE',
                        (session['box_number'], number))
            if cur.fetchone():
                raise WorkflowError('Nomor berkas sudah digunakan. Rekonsiliasi diperlukan.')
            cur.execute("UPDATE arsip_siup SET nomor_berkas=%s, google_form_status='SUBMISSION_CONFIRMED', "
                        "confirmation_method='OFFICER_CONFIRMED', submission_confirmed_at=CURRENT_TIMESTAMP, "
                        'submission_confirmed_by=%s, failure_reason=NULL, updated_at=CURRENT_TIMESTAMP WHERE id=%s',
                        (number, user_id, row['id']))
            cur.execute('UPDATE archive_sessions SET next_file_number=%s,updated_at=CURRENT_TIMESTAMP WHERE id=%s',
                        (number + 1, session['id']))
            self._audit(cur, user, 'SUBMISSION_CONFIRMED', str(row['id']), 'OFFICER_CONFIRMED')
            return self._fetch_record(cur, row['id'])

    def reset_submission(self, record_id: int, user_id: int, not_submitted_confirmed: bool = False, reason: str = '') -> dict:
        """Reconcile uncertainty only after officer checked that no remote entry exists."""
        if not_submitted_confirmed is not True or not str(reason).strip():
            raise WorkflowError('Periksa Google Form dan konfirmasikan data belum terkirim, lalu isi alasan rekonsiliasi.')
        with self._transaction() as cur:
            user, session, row = self._locked_record(cur, record_id, user_id)
            self._legacy_submission(session)
            self._active(session)
            if row['google_form_status'] not in ('SUBMISSION_PENDING', 'FORM_OPENED', 'SUBMISSION_FAILED'):
                raise WorkflowError('Hanya submission belum selesai yang dapat direkonsiliasi.')
            self._update(cur, row['id'], {'google_form_status':'VERIFIED', 'provisional_file_number':None,
                                         'google_form_opened_at':None, 'failure_reason':None})
            self._audit(cur, user, 'SUBMISSION_RECONCILED', str(row['id']), str(reason)[:500])
            return self._fetch_record(cur, row['id'])
