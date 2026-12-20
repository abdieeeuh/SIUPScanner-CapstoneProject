"""Add frozen box batches; existing sessions retain their old submission policy."""

from migrations.migrate import upgrade_columns

COLUMNS = {
    "submission_mode": "VARCHAR(16) NOT NULL DEFAULT 'PER_RECORD'",
    "workflow_stage": "VARCHAR(24) NOT NULL DEFAULT 'COLLECTING'",
    "batch_id": "CHAR(36) NULL",
    "batch_initial_file_number": "INT NULL",
    "batch_record_count": "INT NOT NULL DEFAULT 0",
    "data_finalized_at": "DATETIME NULL",
    "data_finalized_by": "INT NULL",
    "all_confirmed_at": "DATETIME NULL",
    "recap_status": "VARCHAR(16) NOT NULL DEFAULT 'PENDING'",
    "recap_path": "TEXT NULL",
    "recap_failure": "TEXT NULL",
    "recap_lease_token": "CHAR(36) NULL",
    "recap_lease_expires_at": "DATETIME NULL",
    "last_batch_dispatch_at": "DATETIME(6) NULL",
    "restore_review_required": "TINYINT NOT NULL DEFAULT 0",
}


def migrate_box_batch(cur):
    upgrade_columns(cur, "archive_sessions", COLUMNS)
    cur.execute(
        "SELECT archive_session_id,provisional_file_number FROM arsip_siup "
        "WHERE archive_session_id IS NOT NULL AND provisional_file_number IS NOT NULL "
        "GROUP BY archive_session_id,provisional_file_number HAVING COUNT(*)>1"
    )
    if cur.fetchone():
        raise ValueError(
            "Nomor sementara existing duplikat. Rekonsiliasi diperlukan; tidak ada record dihapus."
        )
    cur.execute("SHOW INDEX FROM arsip_siup")
    if "uq_session_provisional" not in {row["Key_name"] for row in cur.fetchall()}:
        cur.execute(
            "ALTER TABLE arsip_siup ADD UNIQUE KEY uq_session_provisional(archive_session_id,provisional_file_number)"
        )
    cur.execute("ALTER TABLE processing_jobs ALTER COLUMN mode SET DEFAULT 'vision'")
