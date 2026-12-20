"""Authorized SQL history queries; large OCR/AI fields are fetched only on demand."""
from __future__ import annotations

from datetime import date, timedelta

from modules.db_manager import get_connection

COLUMNS = ('id,user_id,petugas,uraian_informasi,alamat,tahun,tingkat_perkembangan,jumlah,'
           'nomor_boks,nomor_berkas,folder_arsip,draft_id,archive_session_id,'
           'google_form_status,verification_status,confirmation_method,submission_confirmed_at,created_at')
PENDING = ('VERIFIED', 'BATCH_READY', 'SUBMISSION_PENDING', 'FORM_OPENED', 'SUBMISSION_FAILED',
           'AUTO_QUEUED', 'AUTO_SUBMITTING', 'AUTO_UNCERTAIN')
SCOPES = ('Terkonfirmasi', 'Semua (termasuk draft)', 'Terverifikasi', 'Menunggu Google Form', 'Data lama')


def _actor(cur, user_id):
    cur.execute('SELECT id,role FROM users WHERE id=%s AND is_active=1 AND must_change_password=0', (int(user_id),))
    actor = cur.fetchone()
    if not actor:
        raise PermissionError('Akses akun tidak tersedia. Silakan login kembali.')
    return actor


def _filters(actor, filters):
    clauses, params = [], []
    if actor['role'] != 'admin':
        clauses.append('user_id=%s')
        params.append(actor['id'])
    for key in ('nomor_boks', 'petugas', 'tahun'):
        value = filters.get(key)
        if value is not None and value != '':
            if not isinstance(value, str) or len(value) > 255:
                raise ValueError('Filter riwayat tidak valid.')
            clauses.append(f'{key}=%s')
            params.append(value)
    scope = filters.get('scope', SCOPES[0])
    if scope not in SCOPES:
        raise ValueError('Status riwayat tidak valid.')
    if scope == SCOPES[0]:
        clauses.append("google_form_status='SUBMISSION_CONFIRMED' AND nomor_berkas IS NOT NULL")
    elif scope == SCOPES[2]:
        clauses.append("verification_status='TERVERIFIKASI'")
    elif scope == SCOPES[3]:
        clauses.append('google_form_status IN (' + ','.join(['%s'] * len(PENDING)) + ')')
        params.extend(PENDING)
    elif scope == SCOPES[4]:
        clauses.append("google_form_status='LEGACY_UNRECONCILED'")
    keyword = filters.get('keyword', '')
    if not isinstance(keyword, str) or len(keyword) > 200:
        raise ValueError('Kata pencarian tidak valid.')
    if keyword:
        # Use an explicit non-backslash escape; user wildcards remain literal.
        escaped = keyword.replace('!', '!!').replace('%', '!%').replace('_', '!_')
        clauses.append("(uraian_informasi LIKE %s ESCAPE '!' OR alamat LIKE %s ESCAPE '!')")
        params.extend([f'%{escaped}%'] * 2)
    start, end = filters.get('start'), filters.get('end')
    if start is not None or end is not None:
        if type(start) is not date or type(end) is not date or start > end or end == date.max:
            raise ValueError('Rentang tanggal tidak valid.')
        clauses.append('created_at >= %s AND created_at < %s')
        params.extend([start, end + timedelta(days=1)])
    return (' WHERE ' + ' AND '.join(clauses) if clauses else ''), params


def query_archive_history(user_id, filters=None, page=1, page_size=50):
    """Filter/count/page entirely in SQL, deriving access from the current account."""
    if type(page) is not int or page < 1 or type(page_size) is not int or not 1 <= page_size <= 200:
        raise ValueError('Halaman riwayat tidak valid.')
    with get_connection() as conn:
        with conn.cursor() as cur:
            actor = _actor(cur, user_id)
            where, params = _filters(actor, filters or {})
            cur.execute('SELECT COUNT(*) AS total FROM arsip_siup' + where, tuple(params))
            total = int(cur.fetchone()['total'])
            cur.execute('SELECT ' + COLUMNS + ' FROM arsip_siup' + where + ' ORDER BY id DESC LIMIT %s OFFSET %s',
                        (*params, page_size, (page - 1) * page_size))
            return {'records': list(cur.fetchall()), 'total': total, 'page': page, 'page_size': page_size}


def get_history_detail(user_id, record_id):
    """Sensitive AI output is loaded only for an authorized selected record."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            actor = _actor(cur, user_id)
            where = '' if actor['role'] == 'admin' else ' AND user_id=%s'
            params = (int(record_id),) if not where else (int(record_id), actor['id'])
            cur.execute('SELECT ' + COLUMNS + ',original_ai_output FROM arsip_siup WHERE id=%s' + where, params)
            row = cur.fetchone()
            if not row:
                raise PermissionError('Arsip tidak ditemukan atau tidak dapat diakses.')
            return row


def export_history_records(user_id, filters=None):
    """Export one consistent MySQL snapshot using bounded keyset pages, no OFFSET drift."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            cur.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY')
            actor = _actor(cur, user_id)
            where, params = _filters(actor, filters or {})
            last_id = None
            while True:
                boundary = ((' AND ' if where else ' WHERE ') + 'id < %s') if last_id is not None else ''
                arguments = (*params, last_id, 200) if last_id is not None else (*params, 200)
                cur.execute('SELECT ' + COLUMNS + ' FROM arsip_siup' + where + boundary + ' ORDER BY id DESC LIMIT %s', arguments)
                rows = list(cur.fetchall())
                yield from rows
                if len(rows) < 200:
                    break
                last_id = rows[-1]['id']
