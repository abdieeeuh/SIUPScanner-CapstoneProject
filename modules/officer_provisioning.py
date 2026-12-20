"""Private deployment packages for verified Google Form officers.

Preparing a package never connects to MySQL. Applying is administrator-authorized,
transactional and idempotent; existing accounts/passwords are never overwritten.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import unicodedata
import uuid

from modules import auth_manager as auth
from modules import db_manager as db
from modules.google_form_handler import form_mapping, officer_choices

_HASH = re.compile(r"pbkdf2_sha256\$600000\$[0-9a-f]{32}\$[0-9a-f]{64}")
_PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"


def officer_name(choice: str) -> str:
    """Keep employee identifiers/employment suffixes out of display names."""
    return re.split(r"\s*-\s*\d{6,}\s*(?:-|$)", choice, maxsplit=1)[0].strip()


def _validate_choices(choices) -> tuple[str, ...]:
    values = tuple(choices)
    if not values or any(not isinstance(value, str) for value in values):
        raise ValueError("Daftar pilihan Petugas belum valid atau belum terverifikasi.")
    if len(set(values)) != len(values) or any(
        value != value.strip()
        or not 2 <= len(value) <= 150
        or not 2 <= len(officer_name(value)) <= 150
        or sum(char.isdigit() for char in officer_name(value)) >= 6
        or "\x00" in value
        or "\n" in value
        or "\r" in value
        for value in values
    ):
        raise ValueError(
            "Format pilihan Petugas belum valid. Periksa identitas dan nama sebelum menyiapkan akun."
        )
    return values


def officer_usernames(choices) -> dict[str, str]:
    values = _validate_choices(choices)
    bases = {}
    for value in values:
        name = unicodedata.normalize("NFKD", officer_name(value)).encode("ascii", "ignore").decode().lower()
        base = re.sub(r"[^a-z0-9]+", ".", name).strip(".")[:32].rstrip(".")
        bases[value] = base if len(base) >= 3 else "petugas." + (base or "akun")
    counts = Counter(bases.values())
    result = {
        value: (
            base[:23].rstrip(".") + "." + hashlib.sha256(value.encode()).hexdigest()[:8]
            if counts[base] > 1
            else base
        )
        for value, base in bases.items()
    }
    if len(set(result.values())) != len(result):
        raise ValueError("Username bertabrakan. Administrator perlu memeriksa daftar Petugas.")
    return result


def _verified_choices() -> tuple[tuple[str, ...], str]:
    cache = Path(os.getenv("GOOGLE_FORM_OFFICERS_PATH", ".local/google_form_officers.json"))
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        verified = data["verified_at"]
        if datetime.fromisoformat(verified).tzinfo is None:
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ValueError("Jalankan python -m migrations.verify_google_form sebelum menyiapkan akun.") from exc
    return _validate_choices(officer_choices()), verified


def _private_json(path: Path, value: dict) -> None:
    """Atomic private output; never follow a symlink or replace an unrelated file."""
    if path.is_symlink():
        raise ValueError("Output privat tidak boleh berupa tautan simbolik.")
    descriptor, temporary = tempfile.mkstemp(prefix=".provision-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, default=str)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def prepare_package(output_dir: Path, *, choices=None, verified_at=None) -> dict:
    """Produce hashes for import and a separate private temporary-password list."""
    if choices is None:
        choices, verified_at = _verified_choices()
    values = _validate_choices(choices)
    if not verified_at or datetime.fromisoformat(verified_at).tzinfo is None:
        raise ValueError("Waktu verifikasi form belum tersedia.")
    output_dir = Path(output_dir)
    if output_dir.exists() or output_dir.is_symlink():
        raise ValueError("Paket sudah ada. Gunakan paket yang sama; password tidak dibuat ulang.")
    output_dir.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging = Path(tempfile.mkdtemp(prefix=".officers-", dir=output_dir.parent))
    usernames = officer_usernames(values)
    accounts, lines = (
        [],
        [
            "# Kredensial sementara Petugas — PRIVAT",
            "",
            "Status: DISIAPKAN, BELUM DIIMPOR ke database. Paket ini tidak membuat akun Google.",
            "",
            "Distribusikan hanya akun berstatus CREATED/ALREADY_PROVISIONED pada apply-receipt.json. "
            "Akun existing mempertahankan password sebelumnya. Wajib ganti password saat login pertama. "
            "Serahkan tiap kredensial hanya kepada petugas yang bersangkutan; simpan daftar di tempat terbatas.",
            "",
            "| Nama Petugas | Username | Password Sementara |",
            "|---|---|---|",
        ],
    )
    try:
        for choice in values:
            password = "AV-" + "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(24))
            name = officer_name(choice)
            accounts.append(
                {
                    "username": usernames[choice],
                    "full_name": name,
                    "password_hash": auth._hash_password(password),
                    "role": "petugas",
                    "google_form_officer": choice,
                    "must_change_password": True,
                }
            )
            lines.append(f"| {name.replace('|', r'\|')} | {usernames[choice]} | {password} |")
        package = {
            "schema_version": 1,
            "package_id": str(uuid.uuid4()),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "form_url": form_mapping()["url"],
            "form_verified_at": verified_at,
            "accounts": accounts,
        }
        _private_json(staging / "accounts.json", package)
        fd = os.open(staging / "credentials.md", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
        os.rename(staging, output_dir)
    except Exception:
        shutil.rmtree(staging)
        raise
    return {
        "prepared": len(accounts),
        "package_path": str(output_dir / "accounts.json"),
        "credentials_path": str(output_dir / "credentials.md"),
    }


def load_package(path: Path, *, choices=None) -> dict:
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("File paket akun tidak valid.")
    data = json.loads(path.read_text(encoding="utf-8"))
    valid_choices = set(_validate_choices(officer_choices() if choices is None else choices))
    if (
        not isinstance(data, dict)
        or data.get("schema_version") != 1
        or data.get("form_url") != form_mapping()["url"]
        or not isinstance(data.get("accounts"), list)
        or not data["accounts"]
    ):
        raise ValueError("Format/tujuan paket akun tidak sesuai.")
    UUID = uuid.UUID
    try:
        UUID(data["package_id"])
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Identitas paket akun tidak valid.") from exc
    users, mappings = set(), set()
    for row in data["accounts"]:
        if (
            not isinstance(row, dict)
            or set(row)
            != {
                "username",
                "full_name",
                "password_hash",
                "role",
                "google_form_officer",
                "must_change_password",
            }
            or any(
                not isinstance(row[key], str)
                for key in ("username", "full_name", "password_hash", "google_form_officer")
            )
            or not auth._USERNAME_RE.fullmatch(row["username"])
            or row["username"] in users
            or row["google_form_officer"] not in valid_choices
            or row["google_form_officer"] in mappings
            or row["full_name"] != officer_name(row["google_form_officer"])
            or row["role"] != "petugas"
            or row["must_change_password"] is not True
            or not isinstance(row["password_hash"], str)
            or not _HASH.fullmatch(row["password_hash"])
        ):
            raise ValueError("Data akun tidak valid, ganda, atau mapping form telah berubah.")
        users.add(row["username"])
        mappings.add(row["google_form_officer"])
    return data


def _account_plan(accounts: list[dict], existing: list[dict]) -> list[dict]:
    plan = []
    for account in accounts:
        mapped = [row for row in existing if row.get("google_form_officer") == account["google_form_officer"]]
        if len(mapped) > 1:
            raise ValueError(
                "Lebih dari satu akun memakai mapping Petugas yang sama. Rekonsiliasi administrator diperlukan."
            )
        if mapped:
            row = mapped[0]
            status = (
                "EXISTING_INACTIVE"
                if not row["is_active"]
                else "ALREADY_PROVISIONED"
                if (
                    row["username"] == account["username"]
                    and row["role"] == "petugas"
                    and row["password_hash"] == account["password_hash"]
                )
                else "EXISTING_ACCOUNT"
            )
            plan.append({"username": row["username"], "status": status, "account": account})
        elif any(row["username"].lower() == account["username"] for row in existing):
            raise ValueError(
                "Username sudah dipakai akun dengan mapping berbeda. Periksa akun existing; tidak ada password diubah."
            )
        else:
            plan.append({"username": account["username"], "status": "CREATED", "account": account})
    return plan


def apply_package(path: Path, admin_id: int, backup_dir: Path, *, connection_factory=None) -> dict:
    """Apply all accounts atomically, retaining every existing account and record."""
    package = load_package(path)
    connection = connection_factory or db.get_connection
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cur.execute("START TRANSACTION")
        cur.execute("SELECT GET_LOCK('arsip_officer_provisioning',10) AS acquired")
        if not (cur.fetchone() or {}).get("acquired"):
            raise ValueError("Impor akun sedang berjalan. Coba kembali setelah selesai.")
        try:
            if not auth._admin_allowed(cur, admin_id):
                raise ValueError("Impor memerlukan administrator aktif. Tidak ada akun diubah.")
            cur.execute("SELECT * FROM users FOR UPDATE")
            existing = list(cur.fetchall())
            if not any(
                row["id"] == admin_id and row["role"] == "admin" and row["is_active"] for row in existing
            ):
                raise ValueError("Impor memerlukan administrator aktif. Tidak ada akun diubah.")
            plan = _account_plan(package["accounts"], existing)
            backup_dir = Path(backup_dir)
            backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            backup = backup_dir / ("users-before-import-" + uuid.uuid4().hex + ".json")
            _private_json(
                backup,
                {
                    "database": db.MYSQL_DATABASE,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "package_id": package["package_id"],
                    "users": existing,
                },
            )
            for item in plan:
                if item["status"] != "CREATED":
                    continue
                row = item["account"]
                cur.execute(
                    "INSERT INTO users(username,full_name,password_hash,role,google_form_officer,must_change_password,is_active) "
                    "VALUES(%s,%s,%s,'petugas',%s,1,1)",
                    (row["username"], row["full_name"], row["password_hash"], row["google_form_officer"]),
                )
                auth._audit(cur, admin_id, "USER_REGISTER", row["username"])
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.execute("SELECT RELEASE_LOCK('arsip_officer_provisioning')")
    results = [{"username": item["username"], "status": item["status"]} for item in plan]
    receipt = {
        "package_id": package["package_id"],
        "applied_at": datetime.now(timezone.utc).isoformat(),
        "database": db.MYSQL_DATABASE,
        "backup_path": str(backup),
        "accounts": results,
        "counts": dict(Counter(item["status"] for item in results)),
    }
    _private_json(Path(path).parent / "apply-receipt.json", receipt)
    return receipt
