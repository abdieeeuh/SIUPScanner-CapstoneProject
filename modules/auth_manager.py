"""Local MySQL authentication, administrator provisioning, sessions and optional TOTP.

Account creation is administrator-only. Bootstrap is an explicit local CLI operation;
application startup never creates a default production credential.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import os
import re
import secrets
import struct
import time
from datetime import datetime
from typing import Sequence
from urllib.parse import quote

from modules.db_manager import get_connection

_PBKDF2_ITERATIONS = 600_000
_USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")
TOTP_ISSUER = "Arsip Vision"
SESSION_TTL_DAYS = 1
_DATABASE_ERROR = "Database belum dapat diakses. Hubungi administrator dan coba kembali."


def validate_new_password(password: str) -> tuple[bool, str]:
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        return False, "Password harus 12–1024 karakter. Gunakan frasa sandi yang unik."
    return True, ""


def _hash_password(password: str, salt_hex: str | None = None) -> str:
    salt = salt_hex or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), _PBKDF2_ITERATIONS).hex()
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt}${digest}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iterations_text, salt, expected = stored_hash.split("$", 3)
        iterations = int(iterations_text)
        if scheme != "pbkdf2_sha256" or not 1 <= iterations <= 2_000_000 or len(password) > 1024:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, AttributeError, OverflowError):
        return False


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def build_totp_uri(username: str, secret: str, issuer: str = TOTP_ISSUER) -> str:
    label = quote(f"{issuer}:{username}", safe=":")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"


def generate_totp_code(secret: str, for_time: float | None = None) -> str:
    cleaned = secret.strip().upper().replace(" ", "")
    key = base64.b32decode(cleaned + "=" * ((8 - len(cleaned) % 8) % 8), casefold=True)
    counter = int((time.time() if for_time is None else for_time) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{code_int % 1_000_000:06d}"


def verify_totp_code(secret: str, code: str, window: int = 1, for_time: float | None = None) -> bool:
    clean = re.sub(r"[\s-]+", "", (code or "").strip())
    if not (len(clean) == 6 and clean.isdigit()):
        return False
    base = time.time() if for_time is None else for_time
    try:
        return any(hmac.compare_digest(clean, generate_totp_code(secret, base + step * 30)) for step in range(-window, window + 1))
    except (ValueError, TypeError, base64.binascii.Error, struct.error):
        return False


def generate_totp_qr_png(username: str, secret: str) -> bytes | None:
    try:
        import qrcode
    except ImportError:
        return None
    image = qrcode.make(build_totp_uri(username, secret))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def init_auth_db() -> None:
    """Read-only readiness check; deployment migrations require a separate operator."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT version FROM schema_migrations WHERE version=1")
        if not cur.fetchone():
            raise RuntimeError("Skema belum siap. Administrator perlu menjalankan python -m migrations.migrate.")


def is_default_admin_active() -> bool:
    """Legacy UI compatibility; temporary password status is tracked on each user."""
    return False


def _identity(row: dict) -> dict:
    return {
        "id": int(row["id"]), "username": row["username"], "full_name": row["full_name"],
        "role": row["role"], "totp_enabled": bool(row.get("totp_enabled", 0)),
        "google_form_officer": row.get("google_form_officer"),
        "must_change_password": bool(row.get("must_change_password", 0)),
    }


def _admin_allowed(cur, admin_user_id: int) -> bool:
    cur.execute("SELECT role, is_active FROM users WHERE id = %s AND is_active = 1 AND must_change_password = 0 LIMIT 1 FOR UPDATE", (int(admin_user_id),))
    row = cur.fetchone()
    return bool(row and row["role"] == "admin" and row.get("is_active", 1))


def _audit(cur, actor: int, action: str, target: str) -> None:
    cur.execute(
        "INSERT INTO audit_logs (user_id,action,target,detail) VALUES (%s,%s,%s,'Perubahan pengaturan akun lokal')",
        (int(actor), action, target),
    )


def _mapping_allowed(mapping: str | None, choices: Sequence[str] | None) -> bool:
    """Choices must come from owner-verified form configuration, never an inferred name."""
    return mapping is None or bool(choices and mapping in choices and len(mapping) <= 150)


def register_user(username: str, full_name: str, password: str, confirm_password: str) -> tuple[bool, str]:
    return False, "Pendaftaran akun dilakukan oleh administrator."


def admin_register_user(
    admin_user_id: int, username: str, full_name: str, password: str,
    role: str = "petugas", google_form_officer: str | None = None,
    officer_choices: Sequence[str] | None = None,
) -> tuple[bool, str]:
    uname, fname = username.strip().lower(), " ".join(full_name.split())
    if not _USERNAME_RE.fullmatch(uname) or not 2 <= len(fname) <= 150:
        return False, "Periksa username (3–32 karakter) dan nama lengkap (2–150 karakter)."
    valid, error = validate_new_password(password)
    if not valid:
        return False, error
    if role not in ("admin", "petugas") or not _mapping_allowed(google_form_officer, officer_choices):
        return False, "Peran atau pilihan Petugas Google Form belum valid. Gunakan pilihan yang telah diverifikasi."
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                if not _admin_allowed(cur, admin_user_id):
                    return False, "Akses ditolak. Hanya administrator aktif dapat mendaftarkan akun."
                cur.execute("SELECT id FROM users WHERE username = %s", (uname,))
                if cur.fetchone():
                    return False, "Username sudah terdaftar."
                cur.execute(
                    "INSERT INTO users (username,full_name,password_hash,role,google_form_officer,must_change_password) VALUES (%s,%s,%s,%s,%s,1)",
                    (uname, fname, _hash_password(password), role, google_form_officer),
                )
                _audit(cur, admin_user_id, "USER_REGISTER", uname)
            conn.commit()
    except Exception:
        return False, "Akun belum dapat disimpan. Periksa username dan koneksi database."
    return True, "Akun dibuat. Petugas wajib mengganti password sementara saat login pertama."


def admin_set_officer_mapping(
    admin_user_id: int, target_user_id: int, google_form_officer: str | None,
    officer_choices: Sequence[str] | None = None,
) -> tuple[bool, str]:
    if not _mapping_allowed(google_form_officer, officer_choices):
        return False, "Pilihan Petugas belum terverifikasi pada Google Form."
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                if not _admin_allowed(cur, admin_user_id):
                    return False, "Akses ditolak."
                cur.execute("UPDATE users SET google_form_officer = %s WHERE id = %s", (google_form_officer, int(target_user_id)))
                cur.execute(
                    "INSERT INTO audit_logs (user_id,action,target,detail) VALUES (%s,'OFFICER_MAPPING',%s,'Mapping akun diperbarui')",
                    (int(admin_user_id), str(int(target_user_id))),
                )
            conn.commit()
    except Exception:
        return False, _DATABASE_ERROR
    return True, "Mapping Petugas diperbarui. Snapshot arsip historis tetap tersimpan."


def bootstrap_admin_from_env() -> tuple[bool, str]:
    """Explicit on-host provisioning, refused when any account already exists."""
    username = os.getenv("ARSIP_BOOTSTRAP_USERNAME", "").strip().lower()
    password = os.getenv("ARSIP_BOOTSTRAP_PASSWORD", "")
    full_name = os.getenv("ARSIP_BOOTSTRAP_FULL_NAME", "Administrator").strip()
    if not _USERNAME_RE.fullmatch(username) or not validate_new_password(password)[0] or not 2 <= len(full_name) <= 150:
        return False, "Isi ARSIP_BOOTSTRAP_USERNAME, ARSIP_BOOTSTRAP_PASSWORD (minimal 12 karakter), dan ARSIP_BOOTSTRAP_FULL_NAME."
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT GET_LOCK('arsip_vision_bootstrap_admin', 5) AS acquired")
                if not (cur.fetchone() or {}).get("acquired"):
                    return False, "Bootstrap sedang dijalankan proses lain."
                try:
                    cur.execute("SELECT COUNT(*) AS cnt FROM users")
                    if (cur.fetchone() or {}).get("cnt", 1):
                        return False, "Bootstrap ditolak: akun sudah tersedia. Gunakan administrator yang terdaftar."
                    cur.execute(
                        "INSERT INTO users (username,full_name,password_hash,role,must_change_password) VALUES (%s,%s,%s,'admin',1)",
                        (username, full_name, _hash_password(password)),
                    )
                    conn.commit()
                finally:
                    cur.execute("SELECT RELEASE_LOCK('arsip_vision_bootstrap_admin')")
    except Exception:
        return False, "Bootstrap gagal. Pastikan schema dan migration sudah dijalankan."
    return True, "Administrator dibuat. Hapus variabel bootstrap dari environment setelah selesai."


def _begin_attempt(cur, identity: str) -> tuple[str, bool]:
    """Serialize attempts per hashed identity, including nonexistent accounts."""
    key = hashlib.sha256(identity.encode()).hexdigest()
    cur.execute("INSERT IGNORE INTO auth_login_attempts (username_hash,failures) VALUES (%s,0)", (key,))
    cur.execute("SELECT failures,locked_until,(locked_until > NOW()) AS is_locked FROM auth_login_attempts WHERE username_hash = %s FOR UPDATE", (key,))
    row = cur.fetchone()
    locked = row and row.get("is_locked", bool(row.get("locked_until") and row["locked_until"] > datetime.now()))
    return key, bool(locked)


def _record_attempt(cur, key: str, success: bool) -> None:
    if success:
        cur.execute("DELETE FROM auth_login_attempts WHERE username_hash = %s", (key,))
    else:
        cur.execute(
            "UPDATE auth_login_attempts SET failures = IF(locked_until IS NOT NULL AND locked_until <= NOW(),1,failures+1), "
            "locked_until = IF(failures >= 5,DATE_ADD(NOW(),INTERVAL 15 MINUTE),NULL),updated_at = NOW() WHERE username_hash = %s",
            (key,),
        )


def authenticate_user(username: str, password: str) -> tuple[bool, dict | None, str]:
    uname = username.strip().lower()
    if not _USERNAME_RE.fullmatch(uname) or not isinstance(password, str) or not 1 <= len(password) <= 1024:
        return False, None, "Username atau password tidak valid."
    try:
        init_auth_db()
        with get_connection() as conn:
            with conn.cursor() as cur:
                key, locked = _begin_attempt(cur, "password:" + uname)
                if locked:
                    conn.commit()
                    return False, None, "Terlalu banyak percobaan. Coba kembali setelah 15 menit."
                cur.execute(
                    "SELECT id,username,full_name,password_hash,role,totp_enabled,is_active,google_form_officer,must_change_password FROM users WHERE username = %s LIMIT 1",
                    (uname,),
                )
                row = cur.fetchone()
                # A fixed dummy hash limits account-discovery timing without persisting a default password.
                stored = row["password_hash"] if row else "pbkdf2_sha256$600000$00000000000000000000000000000000$" + "0" * 64
                password_ok = _verify_password(password, stored)
                allowed = bool(row and password_ok and row.get("is_active", 1))
                if allowed and len(password) < 12:
                    cur.execute("UPDATE users SET must_change_password = 1 WHERE id = %s", (int(row["id"]),))
                    row = {**row, "must_change_password": 1}
                _record_attempt(cur, key, allowed)
            conn.commit()
    except Exception:
        return False, None, _DATABASE_ERROR
    if not allowed:
        return False, None, "Username atau password salah, atau akun tidak aktif."
    return True, _identity(row), f"Selamat datang, {row['full_name']}."


def _unused_totp_counter(secret: str, code: str, last_counter: int | None) -> int | None:
    """Match an established TOTP step, rejecting every previously consumed step."""
    clean = re.sub(r"[\s-]+", "", (code or "").strip())
    if not re.fullmatch(r"[0-9]{6}", clean):
        return None
    counter = int(time.time() // 30)
    try:
        for candidate in range(counter + 1, max(0, counter - 1) - 1, -1):
            if (last_counter is None or candidate > last_counter) and hmac.compare_digest(
                clean, generate_totp_code(secret, candidate * 30)
            ):
                return candidate
    except (ValueError, TypeError, base64.binascii.Error, struct.error):
        return None
    return None


def verify_user_totp(user_id: int, code: str) -> tuple[bool, str]:
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                key, locked = _begin_attempt(cur, f"totp:{int(user_id)}")
                if locked:
                    conn.commit()
                    return False, "Terlalu banyak percobaan 2FA. Coba kembali setelah 15 menit."
                cur.execute("SELECT totp_secret,totp_enabled,totp_last_counter FROM users WHERE id = %s AND is_active = 1 LIMIT 1 FOR UPDATE", (int(user_id),))
                row = cur.fetchone()
                counter = (_unused_totp_counter(row["totp_secret"], code, row.get("totp_last_counter"))
                           if row and row["totp_enabled"] and row["totp_secret"] else None)
                valid = counter is not None
                if valid:
                    cur.execute("UPDATE users SET totp_last_counter = %s WHERE id = %s", (counter, int(user_id)))
                _record_attempt(cur, key, valid)
            conn.commit()
    except Exception:
        return False, _DATABASE_ERROR
    return (True, "Verifikasi Authenticator berhasil.") if valid else (False, "Kode salah atau kedaluwarsa. Coba kode terbaru dari Authenticator.")


def enable_user_totp(user_id: int, secret: str, code: str) -> tuple[bool, str]:
    if not verify_totp_code(secret, code):
        return False, "Kode verifikasi tidak cocok. Pastikan QR sudah dipindai dan waktu HP akurat."
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE users SET totp_secret = %s,totp_enabled = 1,totp_last_counter = %s WHERE id = %s AND is_active = 1 AND totp_enabled = 0",
                            (secret.strip().upper(), _unused_totp_counter(secret, code, None), int(user_id)))
                if cur.rowcount == 0:
                    return False, "Akun tidak aktif atau Authenticator sudah diaktifkan."
            conn.commit()
    except Exception:
        return False, _DATABASE_ERROR
    return True, "Authenticator diaktifkan."


def disable_user_totp(user_id: int, password: str) -> tuple[bool, str]:
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT password_hash FROM users WHERE id = %s AND is_active = 1 LIMIT 1", (int(user_id),))
                row = cur.fetchone()
                if not row or not _verify_password(password, row["password_hash"]):
                    return False, "Password tidak sesuai."
                cur.execute("UPDATE users SET totp_secret = NULL,totp_enabled = 0,totp_last_counter = NULL WHERE id = %s", (int(user_id),))
                cur.execute("DELETE FROM user_sessions WHERE user_id = %s", (int(user_id),))
            conn.commit()
    except Exception:
        return False, _DATABASE_ERROR
    return True, "Authenticator dinonaktifkan. Silakan login kembali."


def reset_password_with_totp(username: str, totp_code: str, new_password: str, confirm_password: str) -> tuple[bool, str]:
    return False, "Untuk pemulihan password, hubungi administrator. Reset publik dinonaktifkan."


def list_users() -> list[dict]:
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id,username,full_name,role,totp_enabled,google_form_officer,must_change_password FROM users ORDER BY role,username")
                return [_identity(row) for row in cur.fetchall()]
    except Exception:
        return []


def admin_reset_user_password(admin_user_id: int, target_username: str, new_password: str, confirm_password: str) -> tuple[bool, str]:
    valid, error = validate_new_password(new_password)
    if not valid or new_password != confirm_password:
        return False, error or "Konfirmasi password baru tidak cocok."
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                if not _admin_allowed(cur, admin_user_id):
                    return False, "Akses ditolak."
                cur.execute("SELECT id FROM users WHERE username = %s", (target_username.strip().lower(),))
                target = cur.fetchone()
                if not target:
                    return False, "Akun tidak ditemukan."
                cur.execute("UPDATE users SET password_hash = %s,must_change_password = 1 WHERE id = %s", (_hash_password(new_password), int(target["id"])))
                cur.execute("DELETE FROM user_sessions WHERE user_id = %s", (int(target["id"]),))
                _audit(cur, admin_user_id, "PASSWORD_RESET", str(int(target["id"])))
            conn.commit()
    except Exception:
        return False, _DATABASE_ERROR
    return True, "Password sementara diperbarui dan sesi lama dicabut."


def update_user_profile(user_id: int, full_name: str) -> tuple[bool, str, str]:
    name = " ".join(full_name.split())
    if not 2 <= len(name) <= 150:
        return False, "", "Nama lengkap harus 2–150 karakter."
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE users SET full_name = %s WHERE id = %s AND is_active = 1", (name, int(user_id)))
            conn.commit()
    except Exception:
        return False, "", _DATABASE_ERROR
    return True, name, "Nama profil diperbarui."


def change_user_password(user_id: int, current_password: str, new_password: str, confirm_password: str) -> tuple[bool, str]:
    valid, error = validate_new_password(new_password)
    if not valid or new_password != confirm_password:
        return False, error or "Konfirmasi password baru tidak cocok."
    if current_password == new_password:
        return False, "Gunakan password baru yang berbeda dari password sementara atau password lama."
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT password_hash FROM users WHERE id = %s AND is_active = 1 LIMIT 1", (int(user_id),))
                row = cur.fetchone()
                if not row or not _verify_password(current_password, row["password_hash"]):
                    return False, "Password saat ini salah."
                cur.execute("UPDATE users SET password_hash = %s,must_change_password = 0 WHERE id = %s", (_hash_password(new_password), int(user_id)))
                cur.execute("DELETE FROM user_sessions WHERE user_id = %s", (int(user_id),))
            conn.commit()
    except Exception:
        return False, _DATABASE_ERROR
    return True, "Password diperbarui dan semua sesi lama dicabut. Silakan login kembali."


def _hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode()).hexdigest()


def create_user_session(user_id: int, ttl_days: int = SESSION_TTL_DAYS) -> str:
    raw_token = secrets.token_urlsafe(32)
    days = min(7, max(1, int(ttl_days)))
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE id = %s AND is_active = 1", (int(user_id),))
            if not cur.fetchone():
                raise ValueError("Akun tidak aktif atau tidak ditemukan.")
            cur.execute("DELETE FROM user_sessions WHERE expires_at < NOW()")
            cur.execute("INSERT INTO user_sessions (token_hash,user_id,expires_at) VALUES (%s,%s,DATE_ADD(NOW(),INTERVAL %s DAY))", (_hash_session_token(raw_token), int(user_id), days))
        conn.commit()
    return raw_token


def validate_session_token(raw_token: str) -> dict | None:
    token = (raw_token or "").strip()
    if not 16 <= len(token) <= 256:
        return None
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT u.id,u.username,u.full_name,u.role,u.totp_enabled,u.is_active,u.google_form_officer,u.must_change_password "
                    "FROM user_sessions s JOIN users u ON u.id = s.user_id "
                    "WHERE s.token_hash = %s AND s.expires_at > NOW() AND u.is_active = 1 LIMIT 1",
                    (_hash_session_token(token),),
                )
                row = cur.fetchone()
        return _identity(row) if row else None
    except Exception:
        return None


def revoke_session_token(raw_token: str) -> None:
    if raw_token:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM user_sessions WHERE token_hash = %s", (_hash_session_token(raw_token),))
            conn.commit()


def revoke_all_user_sessions(user_id: int) -> None:
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM user_sessions WHERE user_id = %s", (int(user_id),))
        conn.commit()


def list_users_with_sessions() -> list[dict]:
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT u.id,u.username,u.full_name,u.role,u.totp_enabled,u.is_active,u.created_at,u.google_form_officer,u.must_change_password,"
                    "(SELECT COUNT(*) FROM user_sessions s WHERE s.user_id=u.id AND s.expires_at>NOW()) AS active_sessions "
                    "FROM users u ORDER BY u.role,u.username"
                )
                return [{**row, "id": int(row["id"]), "totp_enabled": bool(row.get("totp_enabled")), "is_active": bool(row.get("is_active")), "active_sessions": int(row.get("active_sessions") or 0)} for row in cur.fetchall()]
    except Exception:
        return []


def admin_update_user_role(admin_user_id: int, target_username: str, new_role: str) -> tuple[bool, str]:
    if new_role not in ("admin", "petugas"):
        return False, "Peran harus admin atau petugas."
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                if not _admin_allowed(cur, admin_user_id):
                    return False, "Akses ditolak."
                cur.execute("SELECT id,role FROM users WHERE username = %s FOR UPDATE", (target_username.strip().lower(),))
                target = cur.fetchone()
                if not target:
                    return False, "Akun tidak ditemukan."
                if target["role"] == "admin" and new_role == "petugas":
                    cur.execute("SELECT id FROM users WHERE role='admin' AND is_active=1 FOR UPDATE")
                    if len(cur.fetchall()) <= 1:
                        return False, "Administrator aktif terakhir tidak dapat diturunkan perannya."
                cur.execute("UPDATE users SET role = %s WHERE id = %s", (new_role, int(target["id"])))
                cur.execute("DELETE FROM user_sessions WHERE user_id = %s", (int(target["id"]),))
                _audit(cur, admin_user_id, "USER_ROLE", str(int(target["id"])))
            conn.commit()
    except Exception:
        return False, _DATABASE_ERROR
    return True, "Peran diperbarui. Sesi lama dicabut."


def admin_set_user_active(admin_user_id: int, target_username: str, is_active: bool) -> tuple[bool, str]:
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                if not _admin_allowed(cur, admin_user_id):
                    return False, "Akses ditolak."
                cur.execute("SELECT id,role FROM users WHERE username = %s FOR UPDATE", (target_username.strip().lower(),))
                target = cur.fetchone()
                if not target:
                    return False, "Akun tidak ditemukan."
                if not is_active and int(target["id"]) == int(admin_user_id):
                    return False, "Anda tidak dapat menonaktifkan akun sendiri."
                if not is_active and target["role"] == "admin":
                    cur.execute("SELECT id FROM users WHERE role='admin' AND is_active=1 FOR UPDATE")
                    if len(cur.fetchall()) <= 1:
                        return False, "Administrator aktif terakhir tidak dapat dinonaktifkan."
                cur.execute("UPDATE users SET is_active = %s WHERE id = %s", (int(bool(is_active)), int(target["id"])))
                if not is_active:
                    cur.execute("DELETE FROM user_sessions WHERE user_id = %s", (int(target["id"]),))
                _audit(cur, admin_user_id, "USER_ACTIVE", str(int(target["id"])))
            conn.commit()
    except Exception:
        return False, _DATABASE_ERROR
    return True, "Status akun diperbarui."


def admin_force_logout_user(admin_user_id: int, target_username: str) -> tuple[bool, str]:
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                if not _admin_allowed(cur, admin_user_id):
                    return False, "Akses ditolak."
                cur.execute("DELETE s FROM user_sessions s JOIN users u ON s.user_id=u.id WHERE u.username = %s", (target_username.strip().lower(),))
                _audit(cur, admin_user_id, "FORCE_LOGOUT", target_username.strip().lower())
            conn.commit()
    except Exception:
        return False, _DATABASE_ERROR
    return True, "Seluruh sesi akun dicabut."


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Provisioning administrator lokal Arsip Vision")
    parser.add_argument("command", choices=["bootstrap-admin"])
    parser.parse_args()
    success, message = bootstrap_admin_from_env()
    print(message)
    raise SystemExit(0 if success else 1)
