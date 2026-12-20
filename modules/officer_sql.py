"""Export a private, replay-safe SQL import from the verified account package.

No database connection is made during export. Import is a DBA operation against
an already migrated, backed-up database using a client that aborts on SQL errors.
Existing passwords, roles, names, activity and historical records are preserved.
"""

from __future__ import annotations

import os
from pathlib import Path

from modules.officer_provisioning import load_package


def _literal(value: str) -> str:
    """Keep UTF-8 exact and avoid MySQL8's differing default string collation."""
    return f"CONVERT(0x{value.encode('utf-8').hex()} USING utf8mb4) COLLATE utf8mb4_unicode_ci"


def _same(column: str, value: str) -> str:
    return f"CAST({column} AS BINARY)=CAST({_literal(value)} AS BINARY)"


def _preflight(account: dict) -> str:
    username = _literal(account["username"])
    mapping = _same("google_form_officer", account["google_form_officer"])
    name = _same("full_name", account["full_name"])
    raw_name = _same("full_name", account["google_form_officer"])
    return f"""
SET @arsip_conflicts=@arsip_conflicts + (
    SELECT COUNT(*) FROM users WHERE username={username} AND NOT (
        COALESCE(({mapping}),0) OR (
            COALESCE(google_form_officer,'')='' AND (({name}) OR ({raw_name}))
        )
    )
) + (SELECT IF(COUNT(*)>1,1,0) FROM users WHERE {mapping});
"""


def _upsert(account: dict) -> str:
    username, name, password, officer = (
        _literal(account[key]) for key in ("username", "full_name", "password_hash", "google_form_officer")
    )
    mapping = _same("google_form_officer", account["google_form_officer"])
    return f"""
INSERT INTO users(username,full_name,password_hash,role,google_form_officer,must_change_password,is_active)
SELECT {username},{name},{password},'petugas',{officer},1,1
WHERE @arsip_allowed=1
AND NOT EXISTS(SELECT 1 FROM users WHERE username={username} OR ({mapping}));
SET @arsip_created=@arsip_created+ROW_COUNT();
SET @arsip_choice_mapped=(SELECT COUNT(*) FROM users WHERE {mapping});
UPDATE users SET google_form_officer={officer}
WHERE @arsip_allowed=1 AND username={username} AND COALESCE(google_form_officer,'')=''
AND @arsip_choice_mapped=0;
SET @arsip_linked=@arsip_linked+ROW_COUNT();
"""


def _script(package: dict) -> str:
    accounts = package["accounts"]
    choices = ",".join(_literal(row["google_form_officer"]) for row in accounts)
    preflight = "".join(_preflight(row) for row in accounts)
    writes = "".join(_upsert(row) for row in accounts)
    receipts = "".join(_credential_receipt(row) for row in accounts)
    package_id = _literal(package["package_id"])
    return f"""-- Arsip Vision: PRIVATE account hashes and exact Google Form officer mappings.
-- Back up the selected database and run migrations before import.
-- Use a fresh MySQL client connection that aborts on errors, without --force.
-- Set @arsip_officer_admin_id to an active local administrator ID in a private driver.
-- Never distribute this SQL file or its output to ordinary officers.
-- No database name is assumed. Existing account passwords are never replaced.
SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci;
SET @arsip_lock=GET_LOCK('arsip_officer_provisioning',10);
SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ;
START TRANSACTION;
SET @arsip_admin_ok=0;
SELECT 1 INTO @arsip_admin_ok FROM users
WHERE id=COALESCE(@arsip_officer_admin_id,0) AND role='admin' AND is_active=1 FOR UPDATE;
SELECT id FROM users WHERE @arsip_admin_ok=1 AND @arsip_lock=1 ORDER BY id FOR UPDATE;
SET @arsip_conflicts=0;
SET @arsip_created=0;
SET @arsip_linked=0;
{preflight}
SET @arsip_allowed=IF(@arsip_lock=1 AND @arsip_admin_ok=1 AND @arsip_conflicts=0,1,0);
{writes}
INSERT INTO audit_logs(user_id,action,target,detail)
SELECT @arsip_officer_admin_id,'OFFICER_SQL_IMPORTED',{package_id},'Verified officer package imported'
WHERE @arsip_allowed=1 AND (@arsip_created>0 OR @arsip_linked>0);
SET @arsip_mapped=(SELECT COUNT(DISTINCT CAST(google_form_officer AS BINARY)) FROM users
    WHERE CAST(google_form_officer AS BINARY) IN ({choices}));
COMMIT;
DO RELEASE_LOCK('arsip_officer_provisioning');
{receipts}
SELECT CASE WHEN @arsip_admin_ok<>1 THEN 'ADMIN_REQUIRED'
    WHEN COALESCE(@arsip_lock,0)<>1 THEN 'LOCK_BUSY'
    WHEN @arsip_conflicts>0 THEN 'CONFLICT'
    WHEN @arsip_mapped={len(accounts)} THEN 'READY' ELSE 'INCOMPLETE' END AS status,
    @arsip_created AS created_accounts,@arsip_linked AS linked_mappings,
    @arsip_mapped AS mapped_choices,{len(accounts)} AS expected_choices,DATABASE() AS target_database;
"""


def _credential_receipt(account: dict) -> str:
    """Report which temporary credentials remain applicable, without hashes."""
    mapping = _same("google_form_officer", account["google_form_officer"])
    password = _same("password_hash", account["password_hash"])
    return f"""
SELECT username,CASE WHEN is_active<>1 THEN 'EXISTING_INACTIVE'
    WHEN role='petugas' AND ({password}) THEN 'PACKAGE_PASSWORD_MATCHES'
    ELSE 'EXISTING_ACCOUNT' END AS credential_status
FROM users WHERE @arsip_allowed=1 AND ({mapping});
"""


def export_officer_sql(package_path: Path, output_path: Path) -> dict:
    """Export validated hashes/mappings without recreating temporary passwords."""
    package = load_package(package_path)
    output_path = Path(output_path)
    if output_path.exists() or output_path.is_symlink():
        raise ValueError("File SQL sudah ada. Gunakan file yang sama; output tidak ditimpa.")
    output_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        descriptor = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise ValueError("Output SQL sudah ada atau berupa tautan simbolik.") from exc
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(_script(package))
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        output_path.unlink(missing_ok=True)
        raise
    return {"account_count": len(package["accounts"]), "sql_path": str(output_path)}
