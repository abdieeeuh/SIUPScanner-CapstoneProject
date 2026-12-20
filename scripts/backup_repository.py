"""Private, verified backup publication to local or separately mounted repositories.

Optional GnuPG encrypts to an operator-provisioned full public-key fingerprint.
No network transfer or key provisioning is implicit. Mount offsite storage first.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile

from modules.backup_manager import _validate_backup


def disk_capacity(path: Path, required_bytes: int = 0, minimum_free_bytes=512 * 1024**2):
    usage = shutil.disk_usage(path)
    if usage.free - required_bytes < minimum_free_bytes:
        raise ValueError('Kapasitas disk backup tidak cukup; dokumen sumber tetap dipertahankan.')
    return {'total_bytes': usage.total, 'free_bytes': usage.free,
            'used_percent': round(100 * usage.used / usage.total, 2)}


def _digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _gpg(arguments, homedir=None):
    executable = shutil.which('gpg')
    if not executable:
        raise ValueError('Instal GnuPG sebelum menggunakan backup terenkripsi.')
    command = [executable, '--batch', '--no-tty']
    if homedir:
        command += ['--homedir', str(homedir)]
    result = subprocess.run(command + arguments, capture_output=True, timeout=600, check=False)
    if result.returncode:
        raise ValueError('Operasi enkripsi/dekripsi backup gagal. Periksa kunci operator secara lokal.')


def publish_backup(source: Path, destination: Path, *, recipient=None, homedir=None,
                   keep: int = 7, minimum_free_bytes=512 * 1024**2) -> Path:
    """Verify plaintext archive then publish atomically; retain only owned verified backups."""
    source, destination = Path(source).resolve(), Path(destination)
    if not destination.is_dir() or destination.is_symlink():
        raise ValueError('Tujuan backup harus direktori yang telah disiapkan, bukan tautan simbolik.')
    if keep < 1:
        raise ValueError('Retensi minimal satu backup.')
    if recipient and not re.fullmatch(r'[A-Fa-f0-9]{40}|[A-Fa-f0-9]{64}', recipient):
        raise ValueError('Gunakan fingerprint penuh kunci publik GnuPG, bukan nama/email/key ID pendek.')
    with zipfile.ZipFile(source) as archive:
        _validate_backup(archive)
    disk_capacity(destination, source.stat().st_size * 2, minimum_free_bytes)
    name = 'arsip-full-' + uuid.uuid4().hex + ('.zip.gpg' if recipient else '.zip')
    final = destination / name
    descriptor, temporary = tempfile.mkstemp(prefix='.backup-', dir=destination)
    os.close(descriptor)
    temporary = Path(temporary)
    marker = final.with_name(final.name + '.json')
    try:
        if recipient:
            _gpg(['--yes', '--trust-model', 'always', '--output', str(temporary),
                  '--encrypt', '--recipient', recipient, str(source)], homedir)
        else:
            with source.open('rb') as origin, temporary.open('wb') as target:
                shutil.copyfileobj(origin, target, 1024 * 1024)
        with temporary.open('rb') as stream:
            os.fsync(stream.fileno())
        metadata = {'format': 'arsip-repository-v1', 'filename': name, 'sha256': _digest(temporary),
                    'size_bytes': temporary.stat().st_size, 'encrypted': bool(recipient)}
        os.replace(temporary, final)
        descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w') as stream:
            json.dump(metadata, stream)
            stream.flush()
            os.fsync(stream.fileno())
        verify_published_backup(final)
    except Exception:
        temporary.unlink(missing_ok=True)
        final.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
        raise
    retain_backups(destination, keep)
    return final


def verify_published_backup(path: Path) -> dict:
    path = Path(path)
    marker = path.with_name(path.name + '.json')
    if path.is_symlink() or marker.is_symlink():
        raise ValueError('Tautan simbolik tidak diperbolehkan pada repositori backup.')
    data = json.loads(marker.read_text())
    if (data.get('format') != 'arsip-repository-v1' or data.get('filename') != path.name
            or data.get('size_bytes') != path.stat().st_size or data.get('sha256') != _digest(path)):
        raise ValueError('Integritas backup tersimpan tidak sesuai manifest.')
    return data


def retain_backups(destination: Path, keep: int):
    if keep < 1:
        raise ValueError('Retensi minimal satu backup.')
    owned = []
    for marker in Path(destination).glob('arsip-full-*.json'):
        path = marker.with_name(marker.name[:-5])
        try:
            verify_published_backup(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue  # Invalid/unrelated files are preserved for operator investigation.
        owned.append(path)
    ordered = sorted(owned, key=lambda path: (path.stat().st_mtime_ns, path.name), reverse=True)
    for path in ordered[keep:]:
        path.unlink()
        path.with_name(path.name + '.json').unlink()


def decrypt_backup(source: Path, destination: Path, *, homedir=None):
    """Decrypt and verify before making plaintext visible at a new private path."""
    source, destination = Path(source), Path(destination)
    verify_published_backup(source)
    if destination.exists() or destination.is_symlink():
        raise ValueError('Tujuan dekripsi sudah ada; backup tidak akan menimpa file.')
    descriptor, temporary = tempfile.mkstemp(prefix='.decrypt-', dir=destination.parent)
    os.close(descriptor)
    temporary = Path(temporary)
    try:
        disk_capacity(destination.parent, source.stat().st_size * 2)
        _gpg(['--yes', '--output', str(temporary), '--decrypt', str(source)], homedir)
        with zipfile.ZipFile(temporary) as archive:
            _validate_backup(archive)
        os.link(temporary, destination)  # Atomic no-overwrite publication on same filesystem.
    finally:
        temporary.unlink(missing_ok=True)
    return destination
