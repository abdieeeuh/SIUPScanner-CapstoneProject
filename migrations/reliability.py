"""Schema 4: durable upload intents, edit versions, and explicit batch delegation.

Additive and resumable. The migration runner creates a private snapshot first.
"""
from migrations.migrate import upgrade_columns

VERSION = 4


def migrate_reliability(cur):
    upgrade_columns(cur, 'users', {'totp_last_counter': 'BIGINT NULL'})
    upgrade_columns(cur, 'archive_sessions', {'batch_dispatch_user_id': 'INT NULL'})
    upgrade_columns(cur, 'arsip_siup', {
        'row_version': 'BIGINT UNSIGNED NOT NULL DEFAULT 0',
        'duplicate_review': 'MEDIUMTEXT NULL',
    })
    # UUIDs and second-resolution timestamps cannot order multiple retries reliably.
    upgrade_columns(cur, 'form_submission_jobs', {
        'dispatch_sequence': 'BIGINT UNSIGNED NOT NULL AUTO_INCREMENT UNIQUE',
    })
    cur.execute('SHOW INDEX FROM arsip_siup')
    indexes = {row['Key_name'] for row in cur.fetchall()}
    for name, columns in {
        'idx_history_officer_date': '(user_id,created_at,id)',
        'idx_history_box_status': '(nomor_boks,google_form_status,nomor_berkas)',
        'idx_document_duplicate': '(file_sha256)',
    }.items():
        if name not in indexes:
            cur.execute(f'ALTER TABLE arsip_siup ADD KEY {name}{columns}')
    cur.execute("SELECT CONSTRAINT_NAME FROM information_schema.KEY_COLUMN_USAGE "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='archive_sessions' "
                "AND CONSTRAINT_NAME='fk_batch_dispatch_user'")
    if not cur.fetchone():
        cur.execute('ALTER TABLE archive_sessions ADD CONSTRAINT fk_batch_dispatch_user '
                    'FOREIGN KEY(batch_dispatch_user_id) REFERENCES users(id)')
    cur.execute('''CREATE TABLE IF NOT EXISTS processing_requests (
        record_id INT PRIMARY KEY, user_id INT NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'WAITING',
        preprocessing VARCHAR(20) NOT NULL DEFAULT 'normal',
        options_json TEXT NOT NULL, source_fingerprint CHAR(64) NOT NULL,
        requested_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
        scheduled_at DATETIME(6) NULL, job_id BIGINT NULL,
        failure_reason VARCHAR(200) NULL,
        INDEX idx_processing_request_wait(status,user_id,requested_at),
        FOREIGN KEY(record_id) REFERENCES arsip_siup(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL
    ) ENGINE=InnoDB''')
    cur.execute("ALTER TABLE processing_jobs ALTER COLUMN mode SET DEFAULT 'ocr'")
