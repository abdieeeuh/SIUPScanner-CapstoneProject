"""Storage/restore guards keep originals and database changes recoverable."""
import hashlib
import io
import json
from pathlib import Path
from unittest.mock import Mock, patch
import uuid
import zipfile

import pytest
from modules import backup_manager as backup
from modules import storage_manager as storage


def backup_bytes(dump=None, members=None, version=4):
    rows = {table: [] for table in backup.TABLES} if dump is None else dump
    files = {'db_dump.json': json.dumps(rows).encode(), **(members or {})}
    manifest = {'schema_version': version, 'checksums': {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}}
    result = io.BytesIO()
    with zipfile.ZipFile(result, 'w') as archive:
        for name, raw in files.items():
            archive.writestr(name, raw)
        archive.writestr('backup_manifest.json', json.dumps(manifest))
    return result.getvalue()


def connection_boundary(columns=None):
    cur = Mock()
    cur.fetchone.return_value = {'n': 0}
    cur.fetchall.return_value = columns or [{'Field': 'id', 'Extra': ''}]
    cur.__enter__ = Mock(return_value=cur)
    cur.__exit__ = Mock(return_value=False)
    conn = Mock()
    conn.cursor.return_value = cur
    conn.__enter__ = Mock(return_value=conn)
    conn.__exit__ = Mock(return_value=False)
    return conn, cur


@pytest.mark.parametrize('records', [[], [('document.png', b'')], [('document.txt', b'x')]])
def test_invalid_draft_upload_does_not_create_a_manifest(tmp_path, records):
    with pytest.raises(ValueError):
        storage.save_draft_documents(2, str(uuid.uuid4()), records, root=tmp_path)
    assert not list(tmp_path.rglob('metadata.json'))


def test_retry_with_changed_group_preserves_every_original(tmp_path):
    identity = str(uuid.uuid4())
    first = storage.save_draft_documents(2, identity, [('first.png', b'original')], root=tmp_path)
    manifest = Path(first['folder']) / 'metadata.json'
    saved = manifest.read_bytes()
    with pytest.raises(ValueError):
        storage.save_draft_documents(2, identity, [('second.png', b'changed')], root=tmp_path)
    assert manifest.read_bytes() == saved
    assert (manifest.parent / 'original_01.png').read_bytes() == b'original'


def test_retry_detects_changed_original_even_when_manifest_was_lost(tmp_path):
    identity = str(uuid.uuid4())
    saved = storage.save_draft_documents(2, identity, [('first.png', b'original')], root=tmp_path)
    folder = Path(saved['folder'])
    (folder / 'metadata.json').unlink()
    with pytest.raises(ValueError):
        storage.save_draft_documents(2, identity, [('first.png', b'changed')], root=tmp_path)
    assert (folder / 'original_01.png').read_bytes() == b'original'
    assert not (folder / 'metadata.json').exists()


@pytest.mark.parametrize('number', [True, 0, -1])
def test_finalizing_requires_positive_official_number(tmp_path, number):
    with pytest.raises(ValueError):
        storage.finalize_draft_documents(2, str(uuid.uuid4()), '00125', number, root=tmp_path)
    assert not list(tmp_path.iterdir())


def test_finalizing_requires_nonempty_physical_box_identity(tmp_path):
    with pytest.raises(ValueError):
        storage.finalize_draft_documents(2, str(uuid.uuid4()), '...', 1, root=tmp_path)
    assert not list(tmp_path.iterdir())


def test_finalized_integrity_failure_never_overwrites_original(tmp_path):
    identity = str(uuid.uuid4())
    storage.save_draft_documents(2, identity, [('first.png', b'original')], root=tmp_path)
    final = storage.finalize_draft_documents(2, identity, '00125', 1, root=tmp_path)
    (final / 'original_01.png').write_bytes(b'tampered')
    with pytest.raises(ValueError):
        storage.finalize_draft_documents(2, identity, '00125', 1, root=tmp_path)
    assert (final / 'original_01.png').read_bytes() == b'tampered'


def test_missing_manifest_member_is_reported_without_modification(tmp_path):
    saved = storage.save_draft_documents(2, str(uuid.uuid4()), [('first.png', b'original')], root=tmp_path)
    folder = Path(saved['folder']); manifest = (folder / 'metadata.json').read_bytes()
    (folder / 'original_01.png').unlink()
    assert storage.check_storage_consistency(folder) == ['Dokumen asli hilang: original_01.png']
    assert (folder / 'metadata.json').read_bytes() == manifest


def test_atomic_manifest_failure_keeps_old_metadata_and_removes_tempfile(tmp_path):
    destination = tmp_path / 'metadata.json'; destination.write_text('{"old": true}')
    with patch('os.replace', side_effect=OSError('disk failure')), pytest.raises(OSError):
        storage._atomic_json(destination, {'new': True})
    assert destination.read_text() == '{"old": true}'
    assert list(tmp_path.iterdir()) == [destination]


def test_document_lookup_handles_missing_folder_and_ignores_metadata(tmp_path):
    assert storage.find_saved_document('') is None
    assert storage.find_saved_document(tmp_path / 'missing') is None
    metadata = tmp_path / 'metadata.json'; metadata.write_text('{}')
    assert storage.find_saved_document(metadata) is None
    assert storage.find_saved_document(tmp_path) is None
    (tmp_path / 'original_02.pdf').write_bytes(b'pdf')
    first = tmp_path / 'original_01.PNG'; first.write_bytes(b'png')
    assert storage.find_saved_document(tmp_path) == first


def test_box_download_missing_or_empty_has_no_fake_archive(tmp_path):
    assert storage.build_boks_zip_bytes('00125', root=tmp_path) is None
    (tmp_path / '00125').mkdir()
    assert storage.build_boks_zip_bytes('00125', root=tmp_path) is None


@pytest.mark.parametrize('user', [None, {'role': 'user', 'is_active': True}, {'role': 'admin', 'is_active': False}])
def test_backup_authorization_requires_active_administrator(user):
    cur = Mock(); cur.fetchone.return_value = user
    with pytest.raises(ValueError):
        backup._authorize(cur, 1)


def test_backup_requires_maintenance_before_connecting(monkeypatch, tmp_path):
    monkeypatch.delenv('ARSIP_MAINTENANCE', raising=False)
    with patch.object(backup, 'get_connection') as connect, pytest.raises(ValueError):
        backup.build_full_backup_zip(tmp_path/'recap.xlsx', tmp_path/'eval.csv')
    connect.assert_not_called()


def test_backup_refuses_a_live_login_session(monkeypatch, tmp_path):
    monkeypatch.setenv('ARSIP_MAINTENANCE', 'true')
    conn, cur = connection_boundary()
    cur.fetchone.side_effect = [{'role': 'admin', 'is_active': True}, {'n': 1}]
    with patch.object(backup, 'get_connection', return_value=conn), pytest.raises(ValueError):
        backup.build_full_backup_zip(tmp_path/'recap.xlsx', tmp_path/'eval.csv', admin_user_id=1)
    assert not any(call.args[0].startswith('START TRANSACTION') for call in cur.execute.call_args_list)


@pytest.mark.parametrize('name', ['../outside.png', 'storage_arsip/../outside.png', '/absolute.png', 'storage_arsip/a\\b.png', 'storage_arsip/C:file.png', 'unexpected.txt'])
def test_unsafe_backup_members_are_rejected_before_database_access(name, tmp_path):
    with patch.object(backup, 'get_connection') as connect:
        okay, message = backup.restore_from_backup_zip(backup_bytes(members={name: b'x'}), tmp_path/'recap', tmp_path/'eval', tmp_path/'storage')
    assert not okay and 'path' in message.lower()
    connect.assert_not_called()


def test_backup_version_and_table_schema_validation():
    for data in (backup_bytes(version=1), backup_bytes(dump={}), backup_bytes(dump={**{name: [] for name in backup.TABLES}, 'users': {}})):
        with zipfile.ZipFile(io.BytesIO(data)) as archive, pytest.raises(ValueError):
            backup._validate_backup(archive)


def test_legacy_backup_adds_empty_queue_tables():
    legacy = {name: [] for name in backup.TABLES if name not in ('processing_users', 'processing_jobs', 'form_submission_jobs')}
    with zipfile.ZipFile(io.BytesIO(backup_bytes(dump=legacy, version=2))) as archive:
        restored = backup._validate_backup(archive)
    assert set(restored) == set(backup.TABLES)
    assert all(restored[name] == [] for name in backup.TABLES)


def test_backup_size_limit_is_checked_before_decompression(monkeypatch):
    monkeypatch.setattr(backup, 'MAX_UNPACKED', 1)
    with zipfile.ZipFile(io.BytesIO(backup_bytes())) as archive, pytest.raises(ValueError, match='Ukuran'):
        backup._validate_backup(archive)


def test_restore_rejects_nonempty_database_without_inserts_or_commit(tmp_path):
    conn, cur = connection_boundary(); cur.fetchone.return_value = {'n': 1}
    with patch.object(backup, 'get_connection', return_value=conn):
        okay, message = backup.restore_from_backup_zip(backup_bytes(), tmp_path/'recap', tmp_path/'eval', tmp_path/'storage')
    assert not okay and 'kosong' in message
    conn.commit.assert_not_called()
    assert not any(call.args[0].startswith('INSERT') for call in cur.execute.call_args_list)


def test_restore_incompatible_columns_roll_back_before_any_file_is_written(tmp_path):
    conn, cur = connection_boundary()
    dump = {name: [] for name in backup.TABLES}; dump['users'] = [{'id': 1, 'unknown_private_field': 'value'}]
    with patch.object(backup, 'get_connection', return_value=conn):
        okay, message = backup.restore_from_backup_zip(backup_bytes(dump=dump, members={'storage_arsip/original.png': b'original'}), tmp_path/'recap', tmp_path/'eval', tmp_path/'storage')
    assert not okay and 'kompatibel' in message
    conn.rollback.assert_called_once(); conn.commit.assert_not_called()
    assert not (tmp_path/'storage'/'original.png').exists()


def test_restore_does_not_insert_generated_columns(tmp_path):
    conn, cur = connection_boundary([{'Field': 'id', 'Extra': ''}, {'Field': 'active_box', 'Extra': 'STORED GENERATED'}])
    dump = {name: [] for name in backup.TABLES}; dump['users'] = [{'id': 1, 'active_box': 'derived'}]
    with patch.object(backup, 'get_connection', return_value=conn):
        okay, _ = backup.restore_from_backup_zip(backup_bytes(dump=dump), tmp_path/'recap', tmp_path/'eval', tmp_path/'storage')
    assert okay
    inserts = [call for call in cur.execute.call_args_list if call.args[0].startswith('INSERT')]
    assert len(inserts) == 1 and inserts[0].args == ('INSERT INTO `users` (`id`) VALUES (%s)', (1,))
    conn.commit.assert_called_once(); conn.rollback.assert_not_called()


def test_restore_write_failure_removes_partial_output_and_rolls_back(tmp_path):
    conn, cur = connection_boundary()
    class FailingWriter:
        def __enter__(self): return self
        def __exit__(self, *args): self.stream.close()
        def write(self, raw):
            self.stream.write(raw[:2]); self.stream.flush()
            raise OSError('confidential connection data must not escape')
    original_fdopen = backup.os.fdopen
    def failing_writer(descriptor, mode):
        writer = FailingWriter(); writer.stream = original_fdopen(descriptor, mode)
        return writer
    with patch.object(backup, 'get_connection', return_value=conn), patch.object(backup.os, 'fdopen', side_effect=failing_writer):
        okay, message = backup.restore_from_backup_zip(backup_bytes(members={'storage_arsip/original.png': b'original'}), tmp_path/'recap', tmp_path/'eval', tmp_path/'storage')
    assert not okay and 'confidential' not in message
    assert not (tmp_path/'storage'/'original.png').exists()
    conn.rollback.assert_called_once(); conn.commit.assert_not_called()


def test_restore_rejects_symlink_escaping_storage_without_database_access(tmp_path):
    root = tmp_path/'storage'; root.mkdir()
    outside = tmp_path/'outside.png'; outside.write_bytes(b'preserve outside')
    (root/'original.png').symlink_to(outside)
    with patch.object(backup, 'get_connection') as connect:
        okay, message = backup.restore_from_backup_zip(backup_bytes(members={'storage_arsip/original.png': b'changed'}), tmp_path/'recap', tmp_path/'eval', root)
    assert not okay and 'path' in message.lower()
    assert outside.read_bytes() == b'preserve outside'
    connect.assert_not_called()


def test_resolved_storage_boundary_catches_link_created_after_initial_check(tmp_path):
    root = tmp_path/'storage'; root.mkdir()
    outside = tmp_path/'outside'; outside.mkdir()
    (root/'00125').symlink_to(outside, target_is_directory=True)
    # Model a race after the earlier symlink check: final resolution still guards root.
    with patch.object(Path, 'is_symlink', return_value=False), pytest.raises(ValueError, match='luar'):
        storage.boks_dir_path('00125', root=root)
    assert not list(outside.iterdir())


def test_backup_manifest_and_checksum_tampering_are_rejected():
    for problem in ('missing_checksum', 'changed_bytes'):
        with zipfile.ZipFile(io.BytesIO(backup_bytes())) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        if problem == 'missing_checksum':
            manifest = json.loads(members['backup_manifest.json']); manifest['checksums'] = {}
            members['backup_manifest.json'] = json.dumps(manifest).encode()
        else:
            members['db_dump.json'] += b'\n'
        result = io.BytesIO()
        with zipfile.ZipFile(result, 'w') as archive:
            for name, raw in members.items(): archive.writestr(name, raw)
        with zipfile.ZipFile(io.BytesIO(result.getvalue())) as archive, pytest.raises(ValueError):
            backup._validate_backup(archive)


def test_duplicate_zip_member_cannot_hide_changed_database_dump():
    result = io.BytesIO(backup_bytes())
    with zipfile.ZipFile(result, 'a') as archive, pytest.warns(UserWarning, match='Duplicate'):
        archive.writestr('db_dump.json', b'changed')
    with zipfile.ZipFile(io.BytesIO(result.getvalue())) as archive, pytest.raises(ValueError, match='anggota'):
        backup._validate_backup(archive)


def test_restore_preserves_existing_recap_instead_of_overwriting_it(tmp_path):
    recap = tmp_path/'recap.xlsx'; recap.write_bytes(b'existing recap')
    with patch.object(backup, 'get_connection') as connect:
        okay, message = backup.restore_from_backup_zip(backup_bytes(members={'rekap_arsip.xlsx': b'backup recap'}), recap, tmp_path/'eval', tmp_path/'storage')
    assert not okay and 'menimpa' in message
    assert recap.read_bytes() == b'existing recap'
    connect.assert_not_called()


def test_consistent_backup_includes_optional_outputs_and_ignores_symlink_files(monkeypatch, tmp_path):
    monkeypatch.setenv('ARSIP_MAINTENANCE', 'true')
    root = tmp_path/'storage'; root.mkdir()
    (root/'original.png').write_bytes(b'synthetic original')
    outside = tmp_path/'outside.png'; outside.write_bytes(b'not in storage')
    (root/'link.png').symlink_to(outside)
    recap = tmp_path/'recap.xlsx'; recap.write_bytes(b'synthetic recap')
    evaluation = tmp_path/'eval.csv'; evaluation.write_bytes(b'synthetic evaluation')
    conn, cur = connection_boundary()
    cur.fetchone.side_effect = [{'role': 'admin', 'is_active': True}, {'n': 0}, {'n': 0}, {'n': 0}]
    cur.fetchall.return_value = []
    with patch.object(backup, 'get_connection', return_value=conn):
        result = backup.build_full_backup_zip(recap, evaluation, root, admin_user_id=1)
    with zipfile.ZipFile(io.BytesIO(result)) as archive:
        assert set(archive.namelist()) == {'db_dump.json', 'backup_manifest.json', 'rekap_arsip.xlsx', 'evaluasi_log.csv', 'storage_arsip/original.png'}
        assert archive.read('storage_arsip/original.png') == b'synthetic original'
        assert backup._validate_backup(archive) == {table: [] for table in backup.TABLES}
    assert any(call.args[0] == 'START TRANSACTION WITH CONSISTENT SNAPSHOT' for call in cur.execute.call_args_list)
