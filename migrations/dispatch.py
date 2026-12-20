"""Durable outbox for authorized Google Form submission. No external calls."""


def migrate_dispatch(cur):
    # Indexed VIRTUAL permits MySQL's FK CASCADE on the base record_id column.
    # Existing outbox tables/receipts remain unchanged by IF NOT EXISTS.
    cur.execute('''CREATE TABLE IF NOT EXISTS form_dispatch_scheduler (
      id INT PRIMARY KEY
    ) ENGINE=InnoDB''')
    cur.execute('INSERT IGNORE INTO form_dispatch_scheduler(id) VALUES(1)')
    cur.execute('''CREATE TABLE IF NOT EXISTS form_submission_jobs (
      id CHAR(36) PRIMARY KEY,record_id INT NOT NULL,user_id INT NOT NULL,
      transport VARCHAR(16) NOT NULL,payload_hash CHAR(64) NOT NULL,
      status VARCHAR(16) NOT NULL DEFAULT 'QUEUED',
      attempted_at DATETIME NULL,lease_expires_at DATETIME NULL,
      remote_response_id VARCHAR(200) NULL,confirmation_method VARCHAR(40) NULL,
      failure_reason VARCHAR(500) NULL,created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      finished_at DATETIME NULL,
      active_record INT GENERATED ALWAYS AS
        (CASE WHEN status IN ('QUEUED','RUNNING','UNCERTAIN','SUBMITTED') THEN record_id ELSE NULL END) VIRTUAL,
      UNIQUE KEY uq_form_active_record(active_record),INDEX idx_form_claim(status,created_at),
      FOREIGN KEY(record_id) REFERENCES arsip_siup(id) ON DELETE CASCADE,
      FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB''')
