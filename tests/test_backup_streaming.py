"""Backup safeguards exercised without production services or real archives."""
import io
from pathlib import Path
from unittest.mock import patch
import zipfile

import pytest
from modules import backup_manager as backup
from tests.test_storage_backup_edges import backup_bytes, connection_boundary


def test_checksum_validation_streams_document_members():
    raw = backup_bytes(members={'storage_arsip/original.png': b'x' * 10000})
    original = zipfile.ZipFile.read
    def guarded(self, name, *args, **kwargs):
        assert not str(name).startswith('storage_arsip/')
        return original(self, name, *args, **kwargs)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive, patch.object(zipfile.ZipFile, 'read', guarded):
        backup._validate_backup(archive)


def test_backup_rejects_running_worker_before_filesystem_snapshot(monkeypatch, tmp_path):
    monkeypatch.setenv('ARSIP_MAINTENANCE', 'true')
    conn, cur = connection_boundary()
    cur.fetchone.side_effect = [{'role': 'admin', 'is_active': True}, {'n': 0}, {'n': 1}]
    with patch.object(backup, 'get_connection', return_value=conn), pytest.raises(ValueError, match='worker'):
        backup.build_full_backup_zip(tmp_path/'x', tmp_path/'y', admin_user_id=1)


def test_stream_backup_never_reads_all_originals(monkeypatch, tmp_path):
    monkeypatch.setenv('ARSIP_MAINTENANCE', 'true')
    root = tmp_path/'storage'; root.mkdir()
    original = root/'original.png'; original.write_bytes(b'x' * 10000)
    conn, cur = connection_boundary()
    cur.fetchone.side_effect = [{'role': 'admin', 'is_active': True}, {'n': 0}, {'n': 0}, {'n': 0}]
    cur.fetchall.return_value = []
    native = Path.read_bytes
    def guarded(path):
        assert path != original
        return native(path)
    output = tmp_path/'snapshot.zip'
    with patch.object(backup, 'get_connection', return_value=conn), patch.object(Path, 'read_bytes', guarded):
        backup.write_full_backup_zip(output, tmp_path/'x', tmp_path/'y', root, admin_user_id=1)
    with zipfile.ZipFile(output) as archive:
        assert archive.read('storage_arsip/original.png') == b'x' * 10000
        backup._validate_backup(archive)


def test_full_backup_rejects_new_draft_missing_original_or_reference_hash(tmp_path):
    for row in ({'draft_id':'uuid'}, {'draft_id':'uuid','folder_arsip':str(tmp_path)}):
        with pytest.raises(ValueError, match='original'):
            backup._check_referenced_originals({'arsip_siup':[row]}, tmp_path, True)


def test_full_backup_checks_database_file_sha256_reference(tmp_path):
    row = {'draft_id':'uuid','archive_session_id':1,'folder_arsip':str(tmp_path),'file_sha256':'a'*64}
    with patch('modules.storage_manager.check_storage_consistency', return_value=['Hash berbeda']) as check:
        with pytest.raises(ValueError, match='Integritas'):
            backup._check_referenced_originals({'arsip_siup':[row]}, tmp_path, True)
    assert check.call_args.kwargs['document_hash'] == 'a' * 64
