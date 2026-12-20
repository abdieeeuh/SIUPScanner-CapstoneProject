"""Complete local backups; restore only into an empty migrated database.

Backup contains credentials and officer mappings: store privately on encrypted,
access-controlled media. Login sessions are never restored.
"""

from __future__ import annotations
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import zipfile
import uuid
from collections.abc import Mapping
from modules.db_manager import get_connection
from modules.storage_manager import STORAGE_ROOT

TABLES = (
    "users",
    "archive_sessions",
    "arsip_siup",
    "peminjaman_arsip",
    "audit_logs",
    "processing_users",
    "processing_jobs",
    "form_submission_jobs",
    "processing_requests",
)
MAX_UNPACKED = 2 * 1024**3


def _authorize(cur, user_id):
    cur.execute("SELECT role,is_active FROM users WHERE id=%s", (user_id,))
    user = cur.fetchone()
    if not user or user["role"] != "admin" or not user["is_active"]:
        raise ValueError("Akses administrator diperlukan.")


def _backup_snapshot(admin_user_id):
    if os.getenv("ARSIP_MAINTENANCE", "").lower() != "true":
        raise ValueError("Hentikan aplikasi dan aktifkan ARSIP_MAINTENANCE=true untuk backup konsisten.")
    with get_connection() as conn, conn.cursor() as cur:
        _authorize(cur, admin_user_id)
        cur.execute("SELECT COUNT(*) AS n FROM user_sessions WHERE expires_at>NOW()")
        if cur.fetchone()["n"]:
            raise ValueError("Cabut seluruh sesi login setelah aplikasi dihentikan sebelum membuat backup.")
        for table in ("processing_jobs", "form_submission_jobs"):
            cur.execute(f"SELECT COUNT(*) AS n FROM `{table}` WHERE status='RUNNING'")
            if cur.fetchone()["n"]:
                raise ValueError("Hentikan seluruh worker sebelum membuat backup konsisten.")
        cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
        dump = {}
        for table in TABLES:
            cur.execute(f"SELECT * FROM `{table}`")
            dump[table] = list(cur.fetchall())
    return dump


def _check_referenced_originals(dump, storage_root, include_files):
    from modules.storage_manager import check_storage_consistency
    for row in dump["arsip_siup"]:
        folder = row.get("folder_arsip")
        if not row.get("draft_id"):
            continue  # Legacy rows without an immutable draft manifest remain identifiable.
        if not folder or not row.get('file_sha256'):
            raise ValueError('Draft baru belum memiliki original dan hash referensi lengkap.')
        if not include_files:
            raise ValueError("Backup lengkap harus menyertakan dokumen asli yang direferensikan database.")
        path = Path(folder).resolve()
        if not path.is_relative_to(storage_root.resolve()):
            raise ValueError("Dokumen database berada di luar lokasi storage backup.")
        if check_storage_consistency(path, draft_id=row["draft_id"],
                                     session_id=row.get("archive_session_id"),
                                     document_hash=row.get("file_sha256")):
            raise ValueError("Integritas dokumen asli gagal; backup tidak dapat dinyatakan lengkap.")


def _write_backup(sink, excel_path, eval_log_path, storage_root, include_files, admin_user_id):
    dump = _backup_snapshot(admin_user_id)
    _check_referenced_originals(dump, storage_root, include_files)
    checksums = {}
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as archive:
        raw = json.dumps(dump, default=str, ensure_ascii=False).encode()
        if len(raw) > 64 * 1024**2:
            raise ValueError("Dump JSON melebihi batas memori; gunakan backup database native dan storage terkoordinasi.")
        archive.writestr("db_dump.json", raw)
        checksums["db_dump.json"] = hashlib.sha256(raw).hexdigest()
        members = [(path, name) for path, name in
                   ((excel_path, "rekap_arsip.xlsx"), (eval_log_path, "evaluasi_log.csv")) if path.exists()]
        if include_files and storage_root.exists():
            members.extend((path, "storage_arsip/" + path.relative_to(storage_root).as_posix())
                           for path in storage_root.rglob("*") if path.is_file() and not path.is_symlink())
        for path, name in members:
            before = path.stat()
            digest = hashlib.sha256()
            with path.open("rb") as source, archive.open(name, "w", force_zip64=True) as target:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
                    target.write(chunk)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("Storage berubah selama backup; hentikan seluruh penulis dan ulangi.")
            checksums[name] = digest.hexdigest()
        manifest = {"schema_version": 5, "app": "Arsip Vision",
                    "storage_root": str(storage_root.resolve()), "checksums": checksums}
        archive.writestr("backup_manifest.json", json.dumps(manifest))


def write_full_backup_zip(destination: Path, excel_path: Path, eval_log_path: Path,
                          storage_root: Path = STORAGE_ROOT, include_files=True, admin_user_id=None):
    """Create a private backup on disk with bounded original-file buffering, never overwrite."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as sink:
            _write_backup(sink, excel_path, eval_log_path, storage_root, include_files, admin_user_id)
            sink.flush()
            os.fsync(sink.fileno())
        with zipfile.ZipFile(destination) as archive:
            _validate_backup(archive)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def build_full_backup_zip(excel_path: Path, eval_log_path: Path, storage_root: Path = STORAGE_ROOT,
                          include_files=True, admin_user_id=None) -> bytes:
    """Compatibility download API; scheduled operators should use write_full_backup_zip."""
    sink = io.BytesIO()
    _write_backup(sink, excel_path, eval_log_path, storage_root, include_files, admin_user_id)
    return sink.getvalue()


def _validate_backup(archive):
    names = archive.namelist()
    if len(names) != len(set(names)) or len(names) > 100000:
        raise ValueError("Daftar anggota backup tidak valid.")
    if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED:
        raise ValueError("Ukuran backup melebihi batas.")
    for name in names:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
            raise ValueError("Jalur/path backup tidak aman.")
        if name not in (
            "db_dump.json",
            "backup_manifest.json",
            "rekap_arsip.xlsx",
            "evaluasi_log.csv",
        ) and not name.startswith("storage_arsip/"):
            raise ValueError("Jalur/path backup tidak dikenali.")
    if archive.getinfo("backup_manifest.json").file_size > 16 * 1024**2 or archive.getinfo("db_dump.json").file_size > 64 * 1024**2:
        raise ValueError("Metadata backup melebihi batas memori.")
    manifest = json.loads(archive.read("backup_manifest.json"))
    if manifest.get("schema_version") not in (2, 3, 4, 5):
        raise ValueError("Backup lama tidak lengkap untuk restore sesi. Gunakan salinan database utuh.")
    checksums = manifest.get("checksums", {})
    if set(checksums) != set(names) - {"backup_manifest.json"}:
        raise ValueError("Manifest backup tidak lengkap.")
    for name, sha in checksums.items():
        with archive.open(name) as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if digest != sha:
            raise ValueError("Checksum backup tidak sesuai.")
    dump = json.loads(archive.read("db_dump.json"))
    if manifest.get("schema_version") == 2:
        dump = {
            **{name: [] for name in ("processing_users", "processing_jobs", "form_submission_jobs")},
            **dump,
        }
    if manifest.get('schema_version') in (2, 3, 4):
        dump = {'processing_requests': [], **dump}
    if set(dump) != set(TABLES) or any(not isinstance(rows, list) for rows in dump.values()):
        raise ValueError("Tabel backup tidak lengkap.")
    return dump


def _recap_is_valid(raw: bytes | None, records=None) -> bool:
    from modules.excel_handler import validate_recap
    return bool(raw) and validate_recap(raw, records)


def _restore_recap(session, source_root, root, outputs, records=None):
    old_status = session.get("recap_status")
    original = session.get("recap_path")
    rebased = None
    if original and source_root:
        path = Path(original).resolve()
        if source_root in path.parents:
            rebased = (root / path.relative_to(source_root)).resolve()
    changed = {
        **session,
        "recap_lease_token": None,
        "recap_lease_expires_at": None,
        "last_batch_dispatch_at": None,
        "recap_path": str(rebased) if rebased else None,
    }
    needs_recap = session.get("submission_mode") == "BOX_BATCH" and (
        session.get("workflow_stage") in ("FINALIZING", "READY_TO_CLOSE", "CLOSED")
        or old_status in ("READY", "PROCESSING")
    )
    if needs_recap and (
        old_status == "PROCESSING" or not rebased or not _recap_is_valid(outputs.get(rebased), records)
    ):
        changed = {
            **changed,
            "workflow_stage": "FINALIZING",
            "recap_status": "FAILED",
            "recap_failure": "Rekap hasil pemulihan perlu dibuat ulang. Konfirmasi dan nomor yang tersimpan tetap dipertahankan.",
        }
    return changed


def _quarantine_attempt(job):
    return {
        **job,
        "status": "UNCERTAIN",
        "lease_expires_at": None,
        "remote_response_id": None,
        "confirmation_method": None,
        "failure_reason": "Status setelah backup belum dapat dipastikan. Periksa respons sebelum mengirim ulang.",
    }


def _unknown_attempt(record):
    # This is a recovery barrier, not evidence that a network request happened.
    from modules.form_dispatch import snapshot_hash

    return {
        "id": str(uuid.uuid4()),
        "record_id": record["id"],
        "user_id": record["user_id"],
        "transport": "browser",
        "payload_hash": snapshot_hash(record),
        "status": "UNCERTAIN",
        "attempted_at": None,
        "lease_expires_at": None,
        "remote_response_id": None,
        "confirmation_method": None,
        "failure_reason": "Backup tidak membuktikan status pengiriman sesudah waktu salinan. Rekonsiliasi diperlukan.",
    }


def prepare_restore_state(dump: dict, source_root: Path | None, root: Path, outputs: dict) -> dict:
    """Create a restore-safe snapshot without changing the supplied backup data.

    A snapshot cannot prove that an unsent record was not submitted later. Every
    frozen, unconfirmed record is therefore quarantined unless a receipt already
    proves acceptance; collection-only drafts retain their local draft state.
    """
    restored = deepcopy(dump)
    source_root = Path(source_root).resolve() if source_root else None
    root = Path(root).resolve()
    restored["archive_sessions"] = [
        {
            **_restore_recap(session, source_root, root, outputs, [
                row for row in restored["arsip_siup"]
                if row.get("archive_session_id") == session["id"]
                and row.get("google_form_status") == "SUBMISSION_CONFIRMED"
            ]),
            "restore_review_required": int(session.get("status") != "COMPLETED"),
        }
        for session in restored["archive_sessions"]
    ]
    sessions = {session["id"]: session for session in restored["archive_sessions"]}
    jobs = [
        (_quarantine_attempt(job) if job.get("status") in ("QUEUED", "RUNNING", "UNCERTAIN") else job)
        for job in restored["form_submission_jobs"]
    ]
    records = []
    for record in restored["arsip_siup"]:
        row = dict(record)
        if row.get("folder_arsip") and source_root:
            original = Path(row["folder_arsip"]).resolve()
            if source_root in original.parents:
                row["folder_arsip"] = str(root / original.relative_to(source_root))
        session = sessions.get(row.get("archive_session_id"))
        related = [index for index, job in enumerate(jobs) if job.get("record_id") == row["id"]]
        receipt = any(jobs[index].get("status") == "SUBMITTED" for index in related)
        pending = row.get("google_form_status") not in ("SUBMISSION_CONFIRMED", "DISCARDED")
        frozen = bool(
            session
            and row.get("provisional_file_number") is not None
            and (
                (
                    session.get("submission_mode") == "BOX_BATCH"
                    and session.get("workflow_stage") != "COLLECTING"
                )
                or row.get("google_form_status")
                in (
                    "SUBMISSION_PENDING",
                    "FORM_OPENED",
                    "SUBMISSION_FAILED",
                    "AUTO_QUEUED",
                    "AUTO_SUBMITTING",
                    "AUTO_UNCERTAIN",
                )
            )
        )
        active_unknown = [index for index in related if jobs[index].get("status") == "UNCERTAIN"]
        if pending and not receipt and (frozen or active_unknown):
            if not active_unknown:
                if related:
                    latest = max(
                        related,
                        key=lambda index: (str(jobs[index].get("created_at", "")), str(jobs[index]["id"])),
                    )
                    jobs[latest] = _quarantine_attempt(jobs[latest])
                else:
                    jobs.append(_unknown_attempt(row))
            row = {
                **row,
                "google_form_status": "AUTO_UNCERTAIN",
                "failure_reason": "Status sesudah pemulihan belum pasti. Jangan mengirim ulang sebelum rekonsiliasi.",
            }
            if session and session.get("submission_mode") == "BOX_BATCH":
                session["workflow_stage"] = "RECONCILIATION"
        records.append(row)
    restored["arsip_siup"] = records
    restored["form_submission_jobs"] = jobs
    restored["processing_users"] = [{**row, "last_claimed": 0} for row in restored["processing_users"]]
    restored["processing_jobs"] = [
        {**row, "status": "QUEUED", "worker_id": None, "lease_token": None, "lease_expires_at": None}
        if row.get("status") == "RUNNING"
        else row
        for row in restored["processing_jobs"]
    ]
    return restored


class _ArchiveOutputs(Mapping):
    """Targets are metadata only; original bytes are streamed during restore."""
    def __init__(self, archive, members):
        self.archive, self.members = archive, members

    def __iter__(self):
        return iter(self.members)

    def __len__(self):
        return len(self.members)

    def __getitem__(self, path):
        return self.archive.read(self.members[path])


def restore_from_backup_zip(
    zip_bytes: bytes | Path,
    excel_path: Path,
    eval_log_path: Path,
    storage_root: Path = STORAGE_ROOT,
    mode: str = "merge",
) -> tuple[bool, str]:
    """Offline operator recovery. No overwrites/deletes; stop the app first.

    Restoring into an empty database is a server-operator action, not a web flow.
    Schema must already be migrated. Refuse occupied storage or existing rows.
    """
    if mode != "merge":
        return False, "Restore replace/destruktif dinonaktifkan. Gunakan database pemulihan kosong."
    try:
        source = io.BytesIO(zip_bytes) if isinstance(zip_bytes, bytes) else zip_bytes
        with zipfile.ZipFile(source) as archive:
            dump = _validate_backup(archive)
            manifest = json.loads(archive.read("backup_manifest.json"))
            source_root = Path(manifest["storage_root"]).resolve() if manifest.get("storage_root") else None
            root = storage_root.resolve()
            outputs = {}
            for name in archive.namelist():
                if name.startswith("storage_arsip/") and not name.endswith("/"):
                    target = (root / name[len("storage_arsip/") :]).resolve()
                    if root not in target.parents:
                        raise ValueError("Jalur/path di luar storage.")
                    outputs[target] = name
            for path, name in ((excel_path, "rekap_arsip.xlsx"), (eval_log_path, "evaluasi_log.csv")):
                if name in archive.namelist():
                    outputs[path.resolve()] = name
            outputs = _ArchiveOutputs(archive, outputs)
            dump = prepare_restore_state(dump, source_root, root, outputs)
            if any(target.exists() for target in outputs):
                raise ValueError("Storage tujuan sudah berisi data; restore tidak akan menimpa file.")
            with get_connection() as conn, conn.cursor() as cur:
                for table in TABLES:
                    cur.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
                    if cur.fetchone()["n"]:
                        raise ValueError("Database tujuan harus kosong. Data existing tidak diubah.")
                written = []
                try:
                    for table in TABLES:
                        cur.execute(f"SHOW COLUMNS FROM `{table}`")
                        columns = cur.fetchall()
                        generated = {r["Field"] for r in columns if "GENERATED" in r.get("Extra", "")}
                        allowed = {r["Field"] for r in columns if r["Field"] not in generated}
                        for row in dump[table]:
                            fields = [key for key in row if key in allowed]
                            if set(row) - allowed - generated:
                                raise ValueError("Kolom backup tidak kompatibel.")
                            sql = (
                                f"INSERT INTO `{table}` ("
                                + ",".join("`" + k + "`" for k in fields)
                                + ") VALUES ("
                                + ",".join(["%s"] * len(fields))
                                + ")"
                            )
                            cur.execute(sql, tuple(row[k] for k in fields))
                    for target, name in outputs.members.items():
                        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                        written.append(target)
                        with os.fdopen(descriptor, "wb") as stream, archive.open(name) as source:
                            while chunk := source.read(1024 * 1024):
                                stream.write(chunk)
                            stream.flush()
                            os.fsync(stream.fileno())
                    _check_referenced_originals(dump, root, True)
                    # Rebase the nine-column recap too, after database folder paths change.
                    from modules.excel_handler import rebuild_excel_from_records, validate_recap
                    for session in dump['archive_sessions']:
                        if session.get('recap_status') != 'READY' or not session.get('recap_path'):
                            continue
                        path = Path(session['recap_path'])
                        if path not in written:
                            continue
                        rows = [row for row in dump['arsip_siup'] if row.get('nomor_boks') == session['box_number']
                                and row.get('google_form_status') == 'SUBMISSION_CONFIRMED']
                        rebuild_excel_from_records(rows, path)
                        if not validate_recap(path, rows, box_number=session['box_number']):
                            raise ValueError('Rekap hasil pemulihan tidak sesuai metadata database.')
                    cur.execute("DELETE FROM user_sessions")
                    conn.commit()
                except Exception:
                    conn.rollback()
                    for target in written:
                        target.unlink(missing_ok=True)
                    raise
    except ValueError as exc:
        return False, str(exc)
    except Exception:
        return (
            False,
            "Pemulihan gagal. Periksa integritas backup dan akses database/storage melalui administrator.",
        )
    return (
        True,
        "Database, sesi, dan original dipulihkan. Login dicabut; periksa hasil restore dan rekonsiliasi submission sebelum melanjutkan pengiriman.",
    )
