"""Existing base schema, invoked only during explicit database setup."""

def init_mysql_schema() -> None:
    from modules.db_manager import get_connection, MYSQL_DATABASE

    """Create database arsip_vision and tables (users, arsip_siup) if missing."""
    with get_connection(use_db=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{MYSQL_DATABASE}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()

    with get_connection(use_db=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id            INT AUTO_INCREMENT PRIMARY KEY,
                    username      VARCHAR(64) NOT NULL UNIQUE,
                    full_name     VARCHAR(150) NOT NULL,
                    password_hash VARCHAR(255) NOT NULL,
                    role          ENUM('admin', 'petugas') NOT NULL DEFAULT 'petugas',
                    totp_secret   VARCHAR(64) NULL,
                    totp_enabled  TINYINT(1) NOT NULL DEFAULT 0,
                    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
            cur.execute("SHOW COLUMNS FROM users")
            existing_cols = {row["Field"] for row in cur.fetchall()}
            if "totp_secret" not in existing_cols:
                cur.execute(
                    "ALTER TABLE users ADD COLUMN totp_secret VARCHAR(64) NULL AFTER role"
                )
            if "totp_enabled" not in existing_cols:
                cur.execute(
                    "ALTER TABLE users ADD COLUMN totp_enabled TINYINT(1) NOT NULL DEFAULT 0 AFTER totp_secret"
                )
            if "is_active" not in existing_cols:
                cur.execute(
                    "ALTER TABLE users ADD COLUMN is_active TINYINT(1) NOT NULL DEFAULT 1 AFTER totp_enabled"
                )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS arsip_siup (
                    id                   INT AUTO_INCREMENT PRIMARY KEY,
                    user_id              INT NULL,
                    petugas              VARCHAR(150) NOT NULL,
                    uraian_informasi     TEXT NOT NULL,
                    alamat               TEXT NOT NULL,
                    tahun                VARCHAR(10) NOT NULL DEFAULT '-',
                    tingkat_perkembangan ENUM('BAIK', 'RUSAK', 'SOBEK') NOT NULL DEFAULT 'BAIK',
                    jumlah               INT NOT NULL DEFAULT 1,
                    nomor_boks           VARCHAR(64) NOT NULL,
                    nomor_berkas         INT NOT NULL,
                    folder_arsip         VARCHAR(500) NOT NULL DEFAULT '',
                    jenis_dokumen        VARCHAR(32) NOT NULL DEFAULT 'SIUP',
                    ocr_text             MEDIUMTEXT NULL,
                    file_sha256          CHAR(64) NULL,
                    created_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_boks_berkas (nomor_boks, nomor_berkas),
                    INDEX idx_arsip_sha256 (file_sha256),
                    CONSTRAINT fk_arsip_user
                        FOREIGN KEY (user_id) REFERENCES users(id)
                        ON DELETE SET NULL
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
            cur.execute("SHOW COLUMNS FROM arsip_siup")
            arsip_cols = {row["Field"] for row in cur.fetchall()}
            if "jenis_dokumen" not in arsip_cols:
                cur.execute(
                    "ALTER TABLE arsip_siup ADD COLUMN jenis_dokumen VARCHAR(32) NOT NULL DEFAULT 'SIUP' AFTER folder_arsip"
                )
            if "ocr_text" not in arsip_cols:
                cur.execute(
                    "ALTER TABLE arsip_siup ADD COLUMN ocr_text MEDIUMTEXT NULL AFTER jenis_dokumen"
                )
            if "file_sha256" not in arsip_cols:
                cur.execute(
                    "ALTER TABLE arsip_siup ADD COLUMN file_sha256 CHAR(64) NULL AFTER ocr_text"
                )
                cur.execute(
                    "ALTER TABLE arsip_siup ADD INDEX idx_arsip_sha256 (file_sha256)"
                )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS peminjaman_arsip (
                    id               INT AUTO_INCREMENT PRIMARY KEY,
                    arsip_id         INT NOT NULL,
                    peminjam_nama    VARCHAR(150) NOT NULL,
                    peminjam_unit    VARCHAR(150) NOT NULL DEFAULT '',
                    petugas_serah    VARCHAR(150) NOT NULL DEFAULT '',
                    tanggal_pinjam   DATE NOT NULL,
                    jatuh_tempo      DATE NOT NULL,
                    tanggal_kembali  DATE NULL,
                    status           ENUM('DIPINJAM', 'DIKEMBALIKAN') NOT NULL DEFAULT 'DIPINJAM',
                    catatan          TEXT NULL,
                    created_at       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_pinjam_status (status, jatuh_tempo),
                    CONSTRAINT fk_pinjam_arsip
                        FOREIGN KEY (arsip_id) REFERENCES arsip_siup(id)
                        ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS user_sessions (
                    token_hash  CHAR(64) PRIMARY KEY,
                    user_id     INT NOT NULL,
                    expires_at  DATETIME NOT NULL,
                    created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_sessions_user (user_id),
                    INDEX idx_sessions_expires (expires_at),
                    CONSTRAINT fk_session_user
                        FOREIGN KEY (user_id) REFERENCES users(id)
                        ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id         INT AUTO_INCREMENT PRIMARY KEY,
                    user_id    INT NULL,
                    username   VARCHAR(64) NOT NULL DEFAULT '',
                    action     VARCHAR(48) NOT NULL,
                    target     VARCHAR(160) NOT NULL DEFAULT '',
                    detail     TEXT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_audit_created (created_at),
                    INDEX idx_audit_action (action),
                    CONSTRAINT fk_audit_user
                        FOREIGN KEY (user_id) REFERENCES users(id)
                        ON DELETE SET NULL
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
        conn.commit()
