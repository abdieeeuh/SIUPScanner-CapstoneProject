"""Run explicitly: python -m migrations.migrate. Stop application before DDL.

A private consistent JSON snapshot precedes DDL. MySQL DDL auto-commits, so
columns/indexes are inspected on each run to make interrupted upgrades resumable.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
from datetime import datetime, timezone
from modules import db_manager as db

SESSION_SQL = '''CREATE TABLE IF NOT EXISTS archive_sessions (
 id BIGINT AUTO_INCREMENT PRIMARY KEY, box_number VARCHAR(64) NOT NULL,
 assigned_user_id INT NOT NULL, default_year VARCHAR(4) NOT NULL,
 default_quantity INT NOT NULL DEFAULT 1, default_condition VARCHAR(5) NULL,
 estimated_document_count INT NULL, status VARCHAR(12) NOT NULL DEFAULT 'ACTIVE',
 next_file_number INT NOT NULL DEFAULT 1,
 started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, completed_at DATETIME NULL,
 created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
 active_box VARCHAR(64) GENERATED ALWAYS AS
 (CASE WHEN status IN ('ACTIVE','PAUSED') THEN box_number ELSE NULL END) STORED,
 active_user INT GENERATED ALWAYS AS
 (CASE WHEN status IN ('ACTIVE','PAUSED') THEN assigned_user_id ELSE NULL END) STORED,
 UNIQUE KEY uq_active_box(active_box), UNIQUE KEY uq_active_user(active_user),
 CONSTRAINT fk_archive_assigned_user FOREIGN KEY(assigned_user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci'''
USER_COLUMNS = {
 'google_form_officer': 'VARCHAR(150) NULL',
 'must_change_password': 'TINYINT(1) NOT NULL DEFAULT 0',
 'updated_at': 'DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP',
}
RECORD_COLUMNS = {
 'draft_id': 'CHAR(36) NULL', 'archive_session_id': 'BIGINT NULL',
 'queue_order': 'INT NOT NULL DEFAULT 0',
 'officer_form_mapping_snapshot': 'VARCHAR(150) NULL',
 'provisional_file_number': 'INT NULL', 'extraction_method': 'VARCHAR(32) NULL',
 'original_ai_output': 'MEDIUMTEXT NULL', 'extraction_metadata': 'MEDIUMTEXT NULL', 'inference_duration': 'DOUBLE NULL',
 'verification_status': "VARCHAR(32) NOT NULL DEFAULT 'LEGACY'",
 'verified_by': 'INT NULL', 'verified_at': 'DATETIME NULL',
 'google_form_status': "VARCHAR(32) NOT NULL DEFAULT 'LEGACY_UNRECONCILED'",
 'google_form_opened_at': 'DATETIME NULL', 'submission_confirmed_at': 'DATETIME NULL',
 'submission_confirmed_by': 'INT NULL', 'confirmation_method': 'VARCHAR(32) NULL',
 'remote_response_id': 'VARCHAR(200) NULL', 'failure_reason': 'TEXT NULL',
 'updated_at': 'DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP',
}


def validate_identifier(value: str) -> str:
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,63}', value):
        raise ValueError('Identifier database tidak valid.')
    return value


def upgrade_columns(cur, table: str, columns: dict) -> None:
    validate_identifier(table)
    cur.execute(f'SHOW COLUMNS FROM `{table}`')
    existing = {r['Field'] for r in cur.fetchall()}
    for column, definition in columns.items():
        validate_identifier(column)
        if column not in existing:
            cur.execute(f'ALTER TABLE `{table}` ADD COLUMN `{column}` {definition}')


def snapshot(destination: Path) -> Path | None:
    """Export every existing table, including credentials, to mode 0600 file."""
    with db.get_connection(use_db=False) as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s', (db.MYSQL_DATABASE,))
            if cur.fetchone() is None:
                return None
    with db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT')
            cur.execute('SHOW TABLES')
            tables = [validate_identifier(next(iter(r.values()))) for r in cur.fetchall()]
            data = {}
            schema = {}
            for table in tables:
                cur.execute(f'SHOW CREATE TABLE `{table}`')
                schema[table] = cur.fetchone()['Create Table']
                cur.execute(f'SELECT * FROM `{table}`')
                data[table] = list(cur.fetchall())
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = destination / ('pre-migration-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f') + '.json')
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump({'database': db.MYSQL_DATABASE, 'schema': schema, 'tables': data}, stream, default=str, ensure_ascii=False)
    return path


def migrate(backup_dir: Path = Path('.local/backups')) -> Path | None:
    validate_identifier(db.MYSQL_DATABASE)
    backup = snapshot(backup_dir)  # failure must abort before any ALTER
    db.init_mysql_schema()
    with db.get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT nomor_boks,nomor_berkas,COUNT(*) AS n FROM arsip_siup WHERE nomor_berkas IS NOT NULL GROUP BY nomor_boks,nomor_berkas HAVING COUNT(*)>1')
            if cur.fetchall():
                raise ValueError('Nomor boks/berkas lama duplikat. Snapshot dibuat; rekonsiliasi dengan SOP sebelum melanjutkan. Tidak ada record dihapus.')
            cur.execute(SESSION_SQL)
            upgrade_columns(cur, 'users', USER_COLUMNS)
            upgrade_columns(cur, 'arsip_siup', RECORD_COLUMNS)
            cur.execute('ALTER TABLE arsip_siup MODIFY nomor_berkas INT NULL')
            cur.execute('SHOW INDEX FROM arsip_siup')
            indexes = {r['Key_name'] for r in cur.fetchall()}
            for name, definition in {
                'uq_draft_id':'UNIQUE KEY uq_draft_id(draft_id)',
                'uq_box_file':'UNIQUE KEY uq_box_file(nomor_boks,nomor_berkas)',
                'idx_session_queue':'KEY idx_session_queue(archive_session_id,queue_order)',
            }.items():
                if name not in indexes:
                    cur.execute(f'ALTER TABLE arsip_siup ADD {definition}')
            cur.execute("SELECT CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND TABLE_NAME='arsip_siup' AND CONSTRAINT_NAME='fk_record_archive_session'", (db.MYSQL_DATABASE,))
            if not cur.fetchone():
                cur.execute('ALTER TABLE arsip_siup ADD CONSTRAINT fk_record_archive_session FOREIGN KEY(archive_session_id) REFERENCES archive_sessions(id)')
            cur.execute('''CREATE TABLE IF NOT EXISTS auth_login_attempts (
                username_hash CHAR(64) PRIMARY KEY, failures INT NOT NULL DEFAULT 0,
                locked_until DATETIME NULL, updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                ON UPDATE CURRENT_TIMESTAMP) ENGINE=InnoDB''')
            cur.execute('''CREATE TABLE IF NOT EXISTS schema_migrations (
                version INT PRIMARY KEY, applied_at DATETIME DEFAULT CURRENT_TIMESTAMP) ENGINE=InnoDB''')
            from migrations.processing import migrate_processing
            from migrations.dispatch import migrate_dispatch
            migrate_processing(cur)
            migrate_dispatch(cur)
            from migrations.box_batch import migrate_box_batch
            migrate_box_batch(cur)
            from migrations.reliability import migrate_reliability
            migrate_reliability(cur)
            cur.execute('INSERT IGNORE INTO schema_migrations(version) VALUES(1),(2),(3),(4)')
        conn.commit()
    return backup


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Migrasi additive. Hentikan aplikasi dan verifikasi backup terlebih dahulu.')
    parser.add_argument('--backup-dir', type=Path, default=Path('.local/backups'))
    args = parser.parse_args()
    result = migrate(args.backup_dir)
    print('Migrasi selesai. Backup privat:', result or 'Database baru, belum ada data lama.')
