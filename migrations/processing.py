"""Additive persistent inference queue; called by the explicit migration runner."""


def migrate_processing(cur):
    # MySQL rejects CASCADE on a base column of a STORED generated column.
    # Indexed VIRTUAL keeps the active-job uniqueness and normal FK cleanup;
    # IF NOT EXISTS deliberately preserves compatible existing MariaDB tables.
    cur.execute('''CREATE TABLE IF NOT EXISTS processing_scheduler (
        id INT PRIMARY KEY, claim_sequence BIGINT NOT NULL DEFAULT 0
    ) ENGINE=InnoDB''')
    cur.execute('INSERT IGNORE INTO processing_scheduler(id) VALUES(1)')
    cur.execute('''CREATE TABLE IF NOT EXISTS processing_users (
        user_id INT PRIMARY KEY, last_claimed BIGINT NOT NULL DEFAULT 0,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB''')
    cur.execute('''CREATE TABLE IF NOT EXISTS processing_workers (
        worker_id VARCHAR(100) PRIMARY KEY, last_seen DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    ) ENGINE=InnoDB''')
    cur.execute('''CREATE TABLE IF NOT EXISTS processing_jobs (
        id BIGINT AUTO_INCREMENT PRIMARY KEY,
        record_id INT NOT NULL, user_id INT NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'QUEUED',
        mode VARCHAR(12) NOT NULL, preprocessing VARCHAR(20) NOT NULL,
        options_json TEXT NOT NULL, source_fingerprint CHAR(64) NOT NULL,
        attempts INT NOT NULL DEFAULT 0, max_attempts INT NOT NULL DEFAULT 2,
        worker_id VARCHAR(100) NULL, lease_token CHAR(36) NULL, lease_expires_at DATETIME NULL,
        queued_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
        started_at DATETIME(6) NULL, finished_at DATETIME(6) NULL,
        failure_reason VARCHAR(500) NULL, duration_seconds DOUBLE NULL,
        active_record INT GENERATED ALWAYS AS
          (CASE WHEN status IN ('QUEUED','RUNNING') THEN record_id ELSE NULL END) VIRTUAL,
        UNIQUE KEY uq_processing_active_record(active_record),
        INDEX idx_processing_claim(status,user_id,queued_at,id),
        INDEX idx_processing_record(record_id,id),
        FOREIGN KEY(record_id) REFERENCES arsip_siup(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB''')
