"""
modules/storage_manager.py
--------------------------
Manages the physical file storage for digitized archive documents.

Folder structure:
    storage_arsip/
    └── {NOMOR_BOKS}/
        ├── [{NO:02d}] {NAMA_PERUSAHAAN} ({TAHUN})/
        │   └── {NOMOR_BOKS}_BERKAS-{NO:02d}_cover.{ext}
        └── rekap_{NOMOR_BOKS}.xlsx
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STORAGE_ROOT = Path("storage_arsip")

# Characters illegal on Linux, Windows, and macOS filesystems
_ILLEGAL_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def sanitize(s: str, max_len: int = 80) -> str:
    """
    Remove filesystem-illegal characters from a string, collapse whitespace,
    and trim to *max_len* characters.

    Safe on Linux, Windows, and macOS.
    """
    s = _ILLEGAL_RE.sub("_", s)          # replace illegal chars with underscore
    s = re.sub(r"\s+", " ", s).strip()   # collapse multiple spaces
    s = re.sub(r"_+", "_", s)            # collapse consecutive underscores
    return s[:max_len].strip(". ")


def build_archive_folder(
    nomor_boks:      str,
    nomor_berkas:    int,
    nama_perusahaan: str,
    tahun:           str,
    root:            Path = STORAGE_ROOT,
) -> Path:
    """
    Return the Path object for an archive's dedicated folder (not yet created).

    Example result:
        storage_arsip/BOKS-01/[01] PT Maju Bersama Logistik (2022)

    Parameters
    ----------
    nomor_boks      : e.g. "BOKS-01"
    nomor_berkas    : integer counter, e.g. 1
    nama_perusahaan : extracted company/institution name (may be empty)
    tahun           : 4-digit year string or "-" / "" if unknown
    root            : storage root directory
    """
    boks_clean = sanitize(nomor_boks.strip()) or "BOKS-XX"

    nama_raw   = (nama_perusahaan or "").strip()
    nama_clean = (
        sanitize(nama_raw)
        if nama_raw and nama_raw not in ("-", "")
        else "Instansi_Tanpa_Nama"
    )

    tahun_s    = (tahun or "").strip()
    tahun_clean = (
        tahun_s
        if re.fullmatch(r"\d{4}", tahun_s)
        else "Tahun_Tidak_Diketahui"
    )

    folder_name = f"[{nomor_berkas:02d}] {nama_clean} ({tahun_clean})"
    return _safe_child(Path(root), boks_clean, folder_name)


def save_document_file(
    raw_bytes:       bytes,
    extension:       str,
    nomor_boks:      str,
    nomor_berkas:    int,
    nama_perusahaan: str,
    tahun:           str,
    root:            Path = STORAGE_ROOT,
) -> tuple[Path, Path]:
    """
    Save the scanned document to the correct folder structure.

    Creates all intermediate directories if they do not exist.

    Parameters
    ----------
    raw_bytes       : raw file content
    extension       : file extension WITHOUT leading dot, e.g. "jpg", "pdf"
    nomor_boks      : e.g. "BOKS-01"
    nomor_berkas    : integer counter, e.g. 1
    nama_perusahaan : extracted company/institution name
    tahun           : 4-digit year string or "-"
    root            : storage root directory (default: storage_arsip/)

    Returns
    -------
    (archive_folder: Path, saved_file: Path)
        archive_folder — directory that was created / already existed
        saved_file     — full path of the written file
    """
    folder = build_archive_folder(
        nomor_boks, nomor_berkas, nama_perusahaan, tahun, root
    )
    folder.mkdir(parents=True, exist_ok=True)

    ext_clean  = extension.lstrip(".").lower().strip() or "jpg"
    if ext_clean not in {"jpg", "jpeg", "png", "pdf"}:
        raise ValueError("Format penyimpanan tidak didukung.")
    boks_clean = sanitize(nomor_boks.strip()) or "BOKS-XX"
    filename   = f"{boks_clean}_BERKAS-{nomor_berkas:02d}_cover.{ext_clean}"
    file_path  = folder / filename

    if file_path.exists():
        if file_path.read_bytes() != raw_bytes:
            raise ValueError("Dokumen asli telah tersimpan dan tidak dapat ditimpa.")
    else:
        with open(file_path, "xb") as fh:
            fh.write(raw_bytes)

    return folder, file_path


def boks_excel_path(
    nomor_boks: str,
    root:       Path = STORAGE_ROOT,
) -> Path:
    """
    Return the path for the per-boks Excel recap file.

    Example:
        storage_arsip/BOKS-01/rekap_BOKS-01.xlsx
    """
    boks_clean = sanitize(nomor_boks.strip()) or "BOKS-XX"
    return _safe_child(Path(root), boks_clean, f"rekap_{boks_clean}.xlsx")


def boks_dir_path(
    nomor_boks: str,
    root:       Path = STORAGE_ROOT,
) -> Path:
    """Return the directory path for a given boks under *root*."""
    boks_clean = sanitize(nomor_boks.strip()) or "BOKS-XX"
    return _safe_child(Path(root), boks_clean)


def find_saved_document(folder_path: str | Path) -> Path | None:
    """Locate the first saved image/PDF document inside an archive folder."""
    if not folder_path:
        return None
    folder = Path(folder_path)
    if not folder.exists() or not folder.is_dir():
        return None
    allowed = {".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif", ".pdf"}
    for item in sorted(folder.iterdir()):
        if item.is_file() and item.suffix.lower() in allowed:
            return item
    return None


def build_boks_zip_bytes(
    nomor_boks: str,
    root:       Path = STORAGE_ROOT,
) -> bytes | None:
    """
    Package all files in *storage_arsip/{nomor_boks}/* (folders + per-boks Excel)
    into an in-memory ZIP archive ready for download.
    Returns None if the boks directory has no files.
    """
    roots = [boks_dir_path(nomor_boks, root), final_box_path(nomor_boks, root)]
    files = []
    for directory in roots:
        if not directory.exists():
            continue
        members = sorted(directory.rglob("*"))
        if any(item.is_symlink() for item in members):
            raise ValueError("Tautan simbolik tidak dapat dimasukkan ke paket arsip.")
        for manifest in directory.rglob("metadata.json"):
            if check_storage_consistency(manifest.parent):
                raise ValueError("Integritas dokumen boks perlu diperiksa sebelum mengunduh.")
        files.extend(item for item in members if item.is_file())
    if not files:
        return None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_path in files:
            archive.write(file_path, arcname=file_path.relative_to(Path(root).resolve()).as_posix())
    return buf.getvalue()


def final_box_path(nomor_boks: str, root: Path = STORAGE_ROOT) -> Path:
    """Canonical originals location; keep historical recap location compatible."""
    import hashlib
    box = sanitize(str(nomor_boks))
    if not box:
        raise ValueError("Nomor boks tidak valid.")
    key = f"BOKS-{box}-{hashlib.sha256(str(nomor_boks).encode()).hexdigest()[:8]}"
    return _safe_child(Path(root), key)


# Persistent draft storage: internal identity precedes official archive numbering.
def _safe_child(root: Path, *parts: str) -> Path:
    root = Path(root).resolve()
    current = root
    for part in parts:
        if not part or part in ('.', '..') or '/' in part or '\\' in part or '\x00' in part:
            raise ValueError('Identitas folder tidak valid.')
        current = current / part
        if current.is_symlink():
            raise ValueError('Tautan simbolik tidak diperbolehkan pada penyimpanan arsip.')
    if not current.resolve().is_relative_to(root):
        raise ValueError('Lokasi dokumen berada di luar penyimpanan arsip.')
    return current


def _atomic_json(path: Path, data: dict) -> None:
    import json
    import os
    import tempfile
    fd, tmp_name = tempfile.mkstemp(prefix='.metadata-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
    finally:
        Path(tmp_name).unlink(missing_ok=True)


def save_draft_documents(
    session_id: str | int,
    draft_id: str,
    documents: list[tuple[str, bytes]],
    root: Path = STORAGE_ROOT,
) -> dict:
    """Preserve grouped originals with immutable UUID identity and SHA-256 manifest.

    Caller validates formats before this function. Retrying identical bytes is safe;
    attempting to replace an existing original is rejected rather than overwritten.
    """
    import hashlib
    import json
    from uuid import UUID
    identifier = str(UUID(str(draft_id)))
    if not re.fullmatch(r'[1-9][0-9]*', str(session_id)):
        raise ValueError('Identitas sesi tidak valid.')
    folder = _safe_child(Path(root), 'drafts', str(session_id), identifier)
    if not documents:
        raise ValueError('Tambahkan setidaknya satu dokumen asli.')
    entries = []
    for index, (name, raw) in enumerate(documents, 1):
        suffix = Path(name).suffix.lower()
        if suffix not in ('.jpg', '.jpeg', '.png', '.pdf') or not raw:
            raise ValueError('Dokumen asli harus JPG, PNG, atau PDF dan tidak kosong.')
        entries.append({'filename': f'original_{index:02d}{suffix}', 'sha256': hashlib.sha256(raw).hexdigest(), 'size_bytes': len(raw)})
    manifest = {'draft_id': identifier, 'session_id': str(session_id), 'state': 'DRAFT', 'documents': entries}
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    metadata = folder / 'metadata.json'
    if metadata.is_symlink():
        raise ValueError('Manifest tidak boleh berupa tautan simbolik.')
    if metadata.exists():
        existing = json.loads(metadata.read_text(encoding='utf-8'))
        _manifest_entries(existing)
        if (existing.get('documents') != entries or existing.get('draft_id') != identifier
                or str(existing.get('session_id')) != str(session_id)):
            raise ValueError('Dokumen asli draft sudah tersimpan dan tidak dapat ditimpa.')
    for entry, (_, raw) in zip(entries, documents):
        target = _safe_child(Path(root), 'drafts', str(session_id), identifier, entry['filename'])
        try:
            with target.open('xb') as stream:
                import os
                os.fchmod(stream.fileno(), 0o600)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            if hashlib.sha256(target.read_bytes()).hexdigest() != entry['sha256']:
                raise ValueError('Isi dokumen tersimpan berbeda. Periksa pemulihan penyimpanan.')
    _atomic_json(metadata, manifest)
    group_hash = entries[0]['sha256'] if len(entries) == 1 else hashlib.sha256(''.join(e['sha256'] for e in entries).encode()).hexdigest()
    return {'folder': str(folder), 'document_hash': group_hash, 'manifest': manifest}


def finalize_draft_documents(
    session_id: str | int,
    draft_id: str,
    nomor_boks: str,
    nomor_berkas: int,
    root: Path = STORAGE_ROOT,
) -> Path:
    """Relocate only after confirmed submission; retry safely after DB/filesystem split.

    Final directory collision is an error. The persistent manifest enables recovery
    when the database commit succeeded before relocation finished.
    """
    import json
    import os
    from uuid import UUID
    identifier = str(UUID(str(draft_id)))
    if isinstance(nomor_berkas, bool) or int(nomor_berkas) < 1:
        raise ValueError('Nomor berkas final tidak valid.')
    source = _safe_child(Path(root), 'drafts', str(session_id), identifier)
    target = _safe_child(final_box_path(nomor_boks, root), f'BERKAS-{int(nomor_berkas):04d}')
    if target.exists():
        metadata = json.loads((target / 'metadata.json').read_text(encoding='utf-8'))
        if metadata.get('draft_id') != identifier:
            raise ValueError('Folder final telah digunakan hardfile lain.')
        if check_storage_consistency(target, draft_id=identifier, session_id=session_id):
            raise ValueError('Integritas dokumen final perlu diperiksa.')
        metadata = {**metadata, 'state': 'CONFIRMED', 'nomor_boks': str(nomor_boks), 'nomor_berkas': int(nomor_berkas)}
        _atomic_json(target / 'metadata.json', metadata)
        return target
    if not source.exists() or check_storage_consistency(source, draft_id=identifier, session_id=session_id):
        raise ValueError('Draft tidak ditemukan atau integritas penyimpanan bermasalah.')
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.rename(source, target)
    metadata = json.loads((target / 'metadata.json').read_text(encoding='utf-8'))
    _atomic_json(target / 'metadata.json', {**metadata, 'state': 'CONFIRMED', 'nomor_boks': str(nomor_boks), 'nomor_berkas': int(nomor_berkas)})
    return target


def _file_hash(path: Path) -> str:
    import hashlib
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _manifest_entries(metadata: dict) -> list[dict]:
    from uuid import UUID
    if not isinstance(metadata, dict) or str(UUID(metadata["draft_id"])) != metadata["draft_id"]:
        raise ValueError("Identitas draft tidak valid.")
    if not re.fullmatch(r"[1-9][0-9]*", str(metadata["session_id"])):
        raise ValueError("Identitas sesi tidak valid.")
    entries = metadata["documents"]
    if not isinstance(entries, list) or not entries:
        raise ValueError("Manifest dokumen kosong.")
    names = set()
    for entry in entries:
        name = entry["filename"]
        if (not re.fullmatch(r"original_[0-9]+\.(jpg|jpeg|png|pdf)", name)
                or name in names or not re.fullmatch(r"[a-f0-9]{64}", entry["sha256"])
                or type(entry["size_bytes"]) is not int or entry["size_bytes"] < 1):
            raise ValueError("Entri manifest tidak valid.")
        names.add(name)
    return entries


def check_storage_consistency(folder: str | Path, *, draft_id=None, session_id=None,
                              document_hash=None) -> list[str]:
    """Verify immutable originals and optional database identity without mutations."""
    import hashlib
    import json
    path = Path(folder)
    findings = []
    try:
        if path.is_symlink() or (path / "metadata.json").is_symlink():
            raise ValueError("Tautan simbolik tidak diperbolehkan.")
        metadata = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
        entries = _manifest_entries(metadata)
        if ((draft_id is not None and str(draft_id) != metadata["draft_id"])
                or (session_id is not None and str(session_id) != str(metadata["session_id"]))):
            raise ValueError("Identitas manifest tidak sesuai database.")
        hashes = [entry["sha256"] for entry in entries]
        combined = hashes[0] if len(hashes) == 1 else hashlib.sha256("".join(hashes).encode()).hexdigest()
        if document_hash is not None and document_hash != combined:
            raise ValueError("Hash kelompok tidak sesuai database.")
        for entry in entries:
            filename = entry["filename"]
            target = _safe_child(path, filename)
            if not target.is_file():
                findings.append(f"Dokumen asli hilang: {filename}")
            elif _file_hash(target) != entry["sha256"]:
                findings.append(f"Hash dokumen berbeda: {filename}")
            elif target.stat().st_size != entry["size_bytes"]:
                findings.append(f"Ukuran dokumen berbeda: {filename}")
        actual = {item.name for item in path.iterdir() if item.name != "metadata.json"}
        if actual - {entry["filename"] for entry in entries}:
            findings.append("Terdapat file yang tidak tercatat pada manifest.")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        findings.append("Manifest penyimpanan tidak dapat diverifikasi.")
    return findings


def find_orphan_documents(records: list[dict], root: Path = STORAGE_ROOT) -> list[dict]:
    """Read-only reconciliation report. Never delete data after a failed DB save."""
    expected = {Path(row["folder_arsip"]).resolve() for row in records if row.get("folder_arsip")}
    findings = []
    candidates = {manifest.parent for manifest in Path(root).rglob("metadata.json")}
    candidates.update(path for path in (Path(root) / "drafts").glob("*/*") if path.is_dir())
    candidates.update(path for path in Path(root).glob("BOKS-*/BERKAS-*") if path.is_dir())
    for candidate in sorted(candidates):
        folder = candidate.resolve()
        issues = check_storage_consistency(folder)
        if folder not in expected:
            findings.append({"folder": str(folder), "status": "ORPHAN", "findings": issues})
        elif issues:
            findings.append({"folder": str(folder), "status": "INVALID", "findings": issues})
    for folder in expected:
        if not folder.is_relative_to(Path(root).resolve()) or not folder.is_dir():
            findings.append({"folder": str(folder), "status": "MISSING_OR_OUTSIDE_ROOT", "findings": []})
    return findings
