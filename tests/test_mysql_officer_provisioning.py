"""Real transactions on synthetic officers in a disposable DB; never production."""

import json
import os
import uuid
from unittest.mock import patch
import pytest
from modules import db_manager as db
from modules import auth_manager as auth
from modules.officer_provisioning import prepare_package, apply_package

pytestmark = pytest.mark.skipif(
    os.getenv("ARSIP_MYSQL_TEST") != "1", reason="Dedicated disposable database not enabled"
)


@pytest.fixture
def provision(tmp_path):
    assert db.MYSQL_DATABASE == "arsip_test" and db.MYSQL_PORT == 13306
    tag = uuid.uuid4().hex[:10].translate(str.maketrans("0123456789", "ghijklmnop"))
    choices = (f"Petugas {tag} A-123456789012345678-PNS", f"Petugas {tag} B-123456789012345679-PPPK")
    folder = tmp_path / "package"
    prepare_package(folder, choices=choices, verified_at="2026-12-10T00:00:00+00:00")
    rows = json.loads((folder / "accounts.json").read_text())["accounts"]
    with db.get_connection() as c, c.cursor() as q:
        q.execute(
            "INSERT INTO users(username,full_name,password_hash,role) VALUES(%s,'Provision admin','unused','admin')",
            ("admin_" + tag,),
        )
        uid = q.lastrowid
        c.commit()
    try:
        with patch("modules.officer_provisioning.officer_choices", return_value=choices):
            yield uid, folder, rows, choices
    finally:
        with db.get_connection() as c, c.cursor() as q:
            q.execute("DELETE FROM audit_logs WHERE user_id=%s", (uid,))
            q.execute(
                "DELETE FROM users WHERE google_form_officer IN (%s,%s) OR username IN (%s,%s) OR id=%s",
                (*choices, *(r["username"] for r in rows), uid),
            )
            c.commit()


def test_real_import_mapping_login_and_replay_preserve_password(provision, tmp_path):
    uid, folder, rows, _ = provision
    result = apply_package(folder / "accounts.json", uid, tmp_path / "backups")
    assert result["counts"] == {"CREATED": 2}
    passwords = {
        line.split("|")[2].strip(): line.split("|")[3].strip()
        for line in (folder / "credentials.md").read_text().splitlines()
        if line.startswith("| Petugas ")
    }
    for row in rows:
        ok, user, _ = auth.authenticate_user(row["username"], passwords[row["username"]])
        assert ok and user["must_change_password"] is True
        assert user["google_form_officer"] == row["google_form_officer"]
    replay = apply_package(folder / "accounts.json", uid, tmp_path / "backups")
    assert replay["counts"] == {"ALREADY_PROVISIONED": 2}
    with db.get_connection() as c, c.cursor() as q:
        q.execute("SELECT COUNT(*) AS n FROM audit_logs WHERE user_id=%s AND action='USER_REGISTER'", (uid,))
        assert q.fetchone()["n"] == 2
        q.execute("SELECT password_hash FROM users WHERE username=%s", (rows[0]["username"],))
        assert q.fetchone()["password_hash"] == rows[0]["password_hash"]
    backup = json.loads(__import__("pathlib").Path(result["backup_path"]).read_text())
    assert all(row["username"] != rows[0]["username"] for row in backup["users"])


def test_existing_account_is_not_replaced_or_reset(provision, tmp_path):
    uid, folder, rows, choices = provision
    original_hash = auth._hash_password("Existing private passphrase!")
    with db.get_connection() as c, c.cursor() as q:
        q.execute(
            "INSERT INTO users(username,full_name,password_hash,google_form_officer) VALUES(%s,'Existing name',%s,%s)",
            (rows[0]["username"], original_hash, choices[0]),
        )
        c.commit()
    receipt = apply_package(folder / "accounts.json", uid, tmp_path / "backups")
    assert receipt["counts"] == {"EXISTING_ACCOUNT": 1, "CREATED": 1}
    with db.get_connection() as c, c.cursor() as q:
        q.execute("SELECT full_name,password_hash FROM users WHERE username=%s", (rows[0]["username"],))
        saved = q.fetchone()
    assert saved["full_name"] == "Existing name" and saved["password_hash"] == original_hash


def test_username_conflict_rolls_back_all_candidates(provision, tmp_path):
    uid, folder, rows, _ = provision
    with db.get_connection() as c, c.cursor() as q:
        q.execute(
            "INSERT INTO users(username,full_name,password_hash) VALUES(%s,'Existing unmatched','unchanged')",
            (rows[1]["username"],),
        )
        c.commit()
    with pytest.raises(ValueError, match="mapping berbeda"):
        apply_package(folder / "accounts.json", uid, tmp_path / "backups")
    with db.get_connection() as c, c.cursor() as q:
        q.execute("SELECT id FROM users WHERE username=%s", (rows[0]["username"],))
        assert q.fetchone() is None


def test_inactive_admin_cannot_import(provision, tmp_path):
    uid, folder, rows, _ = provision
    with db.get_connection() as c, c.cursor() as q:
        q.execute("UPDATE users SET is_active=0 WHERE id=%s", (uid,))
        c.commit()
    with pytest.raises(ValueError, match="administrator aktif"):
        apply_package(folder / "accounts.json", uid, tmp_path / "backups")
    assert not (folder / "apply-receipt.json").exists()


def test_revocation_serializes_with_authorized_import_and_blocks_next_import(provision, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    uid, folder, _, _ = provision
    original = auth._admin_allowed
    started = threading.Event()
    tasks = []

    def revoke_after_check(cur, admin_id):
        allowed = original(cur, admin_id)
        def revoke():
            with db.get_connection() as c, c.cursor() as q:
                started.set()
                q.execute("UPDATE users SET is_active=0 WHERE id=%s", (uid,))
                c.commit()
        tasks.append(pool.submit(revoke))
        assert started.wait(2)
        return allowed

    with ThreadPoolExecutor(max_workers=1) as pool:
        with patch("modules.officer_provisioning.auth._admin_allowed", side_effect=revoke_after_check):
            result = apply_package(folder / "accounts.json", uid, tmp_path / "backups")
        for task in tasks:
            task.result(timeout=5)
    assert result['counts'] == {'CREATED': 2}
    with pytest.raises(ValueError, match='administrator aktif'):
        apply_package(folder / "accounts.json", uid, tmp_path / "backups")


def test_lost_receipt_after_commit_is_recovered_without_reset(provision, tmp_path):
    from modules import officer_provisioning as module

    uid, folder, _, _ = provision
    write = module._private_json

    def unavailable_receipt(path, data):
        if path.name == "apply-receipt.json":
            raise OSError("receipt storage unavailable")
        return write(path, data)

    with patch.object(module, "_private_json", side_effect=unavailable_receipt), pytest.raises(OSError):
        apply_package(folder / "accounts.json", uid, tmp_path / "backups")
    result = apply_package(folder / "accounts.json", uid, tmp_path / "backups")
    assert result["counts"] == {"ALREADY_PROVISIONED": 2}


def test_failure_after_first_insert_rolls_back_users_and_audit(provision, tmp_path):
    uid, folder, rows, _ = provision
    audit = auth._audit

    def fail_after_first_insert(cur, actor, action, target):
        audit(cur, actor, action, target)
        raise RuntimeError("synthetic transaction interruption")

    with (
        patch("modules.officer_provisioning.auth._audit", side_effect=fail_after_first_insert),
        pytest.raises(RuntimeError),
    ):
        apply_package(folder / "accounts.json", uid, tmp_path / "backups")
    with db.get_connection() as c, c.cursor() as q:
        q.execute(
            "SELECT COUNT(*) AS n FROM users WHERE username IN (%s,%s)",
            tuple(row["username"] for row in rows),
        )
        assert q.fetchone()["n"] == 0
        q.execute("SELECT COUNT(*) AS n FROM audit_logs WHERE user_id=%s", (uid,))
        assert q.fetchone()["n"] == 0
