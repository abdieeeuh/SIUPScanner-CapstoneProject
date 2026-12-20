"""SQL deployment exports use verified mappings and preserve account secrets."""

from unittest.mock import patch
import json, os, uuid
import pytest
from modules.officer_provisioning import prepare_package
from modules.officer_sql import export_officer_sql
from modules import db_manager as db


@pytest.fixture
def bundle(tmp_path):
    tag = uuid.uuid4().hex[:8].translate(str.maketrans("0123456789", "ghijklmnop"))
    choices = (f"PETUGAS {tag} A D'Æng-123456789012345678-PNS", f"PETUGAS {tag} B-Magang-Mahasiswa")
    folder = tmp_path / "officers"
    prepare_package(folder, choices=choices, verified_at="2026-12-10T00:00:00+00:00")
    with patch("modules.officer_provisioning.officer_choices", return_value=choices):
        yield folder, json.loads((folder / "accounts.json").read_text())["accounts"]


def test_export_is_private_does_not_include_plaintext_passwords_and_keeps_utf8_exact(bundle):
    folder, rows = bundle
    target = folder / "officer_accounts.sql"
    result = export_officer_sql(folder / "accounts.json", target)
    assert result["account_count"] == 2 and target.stat().st_mode & 0o777 == 0o600
    text = target.read_text()
    assert "START TRANSACTION" in text and "COMMIT" in text and "@arsip_officer_admin_id" in text
    for row in rows:
        assert row["google_form_officer"].encode().hex() in text
    assert "SET password_hash" not in text and "AV-" not in text
    assert "AS credential_status" in text


def test_export_refuses_overwrite_and_symlink(bundle, tmp_path):
    folder, _ = bundle
    target = folder / "officer_accounts.sql"
    export_officer_sql(folder / "accounts.json", target)
    old = target.read_bytes()
    with pytest.raises(ValueError):
        export_officer_sql(folder / "accounts.json", target)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("untouched")
    link = folder / "link.sql"
    link.symlink_to(elsewhere)
    with pytest.raises(ValueError):
        export_officer_sql(folder / "accounts.json", link)
    assert target.read_bytes() == old and elsewhere.read_text() == "untouched"


def test_cli_sql_export_prints_counts_and_path_only(bundle, capsys):
    from scripts.provision_officers import main

    folder, _ = bundle
    assert main(["export-sql", str(folder / "accounts.json"), "--output", str(folder / "accounts.sql")]) == 0
    output = capsys.readouterr().out
    assert "account_count" in output and "123456789012345678" not in output and "AV-" not in output


def test_partial_sql_write_is_removed_and_error_remains_visible(bundle):
    folder, _ = bundle
    target = folder / "incomplete.sql"
    with patch("modules.officer_sql._script", side_effect=OSError("disk full")):
        with pytest.raises(OSError):
            export_officer_sql(folder / "accounts.json", target)
    assert not target.exists()


def execute_sql(cur, path):
    commands = "\n".join(line for line in path.read_text().splitlines() if not line.lstrip().startswith("--"))
    results = []
    for statement in commands.split(";"):
        if statement.strip():
            cur.execute(statement)
            if cur.description:
                results.extend(cur.fetchall())
    return results


@pytest.mark.skipif(os.getenv("ARSIP_MYSQL_TEST") != "1", reason="Disposable SQL required")
def test_native_sql_admin_mapping_idempotence_password_preservation_and_conflict(bundle):
    folder, rows = bundle
    target = folder / "accounts.sql"
    export_officer_sql(folder / "accounts.json", target)
    assert db.MYSQL_DATABASE == "arsip_test" and db.MYSQL_PORT == 13306
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users(username,full_name,password_hash,role) VALUES(%s,'SQL admin','unused','admin')",
            ("sql_admin_" + uuid.uuid4().hex[:10],),
        )
        admin = cur.lastrowid
        cur.execute(
            "INSERT INTO users(username,full_name,password_hash) VALUES(%s,%s,%s)",
            (rows[0]["username"], rows[0]["full_name"], "existing-password-hash"),
        )
        conn.commit()
        try:
            cur.execute("SET @arsip_officer_admin_id=NULL")
            denied = execute_sql(cur, target)[-1]
            assert denied["status"] == "ADMIN_REQUIRED"
            cur.execute("SELECT google_form_officer FROM users WHERE username=%s", (rows[0]["username"],))
            assert cur.fetchone()["google_form_officer"] is None
            cur.execute("SET @arsip_officer_admin_id=%s", (admin,))
            cur.execute(
                "UPDATE users SET full_name='Unrelated existing account' WHERE username=%s",
                (rows[0]["username"],),
            )
            conn.commit()
            assert execute_sql(cur, target)[-1]["status"] == "CONFLICT"
            cur.execute("SELECT COUNT(*) AS n FROM users WHERE username=%s", (rows[1]["username"],))
            assert cur.fetchone()["n"] == 0
            cur.execute(
                "UPDATE users SET full_name=%s WHERE username=%s", (rows[0]["full_name"], rows[0]["username"])
            )
            conn.commit()
            imported = execute_sql(cur, target)
            result = imported[-1]
            assert result["status"] == "READY" and result["mapped_choices"] == 2
            receipts = {
                row["username"]: row["credential_status"] for row in imported if "credential_status" in row
            }
            assert receipts == {
                rows[0]["username"]: "EXISTING_ACCOUNT",
                rows[1]["username"]: "PACKAGE_PASSWORD_MATCHES",
            }
            cur.execute(
                "SELECT password_hash,google_form_officer FROM users WHERE username=%s",
                (rows[0]["username"],),
            )
            saved = cur.fetchone()
            assert (
                saved["password_hash"] == "existing-password-hash"
                and saved["google_form_officer"] == rows[0]["google_form_officer"]
            )
            assert execute_sql(cur, target)[-1]["created_accounts"] == 0
            cur.execute("SELECT password_hash FROM users WHERE username=%s", (rows[1]["username"],))
            assert cur.fetchone()["password_hash"] == rows[1]["password_hash"]
            cur.execute(
                "UPDATE users SET google_form_officer='conflicting choice' WHERE username=%s",
                (rows[0]["username"],),
            )
            conn.commit()
            conflict = execute_sql(cur, target)[-1]
            assert conflict["status"] == "CONFLICT"
            cur.execute("SELECT google_form_officer FROM users WHERE username=%s", (rows[0]["username"],))
            assert cur.fetchone()["google_form_officer"] == "conflicting choice"
        finally:
            cur.execute("DELETE FROM audit_logs WHERE user_id=%s", (admin,))
            cur.execute(
                "DELETE FROM users WHERE username IN (%s,%s) OR id=%s",
                (*(row["username"] for row in rows), admin),
            )
            conn.commit()
