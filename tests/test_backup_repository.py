"""Private synthetic backup repositories; never reads operational data."""
import json
import shutil
import subprocess
from unittest.mock import patch

import pytest
from scripts import backup_repository as repository
from tests.test_storage_backup_edges import backup_bytes


def source_zip(tmp_path):
    source = tmp_path/'source.zip'; source.write_bytes(backup_bytes())
    destination = tmp_path/'repository'; destination.mkdir()
    return source, destination


def test_publication_verified_private_and_retention_preserves_unrelated_files(tmp_path):
    source, destination = source_zip(tmp_path)
    first = repository.publish_backup(source, destination, keep=1)
    assert first.stat().st_mode & 0o777 == 0o600
    unrelated = destination/'notes.txt'; unrelated.write_text('keep')
    damaged = destination/'arsip-full-damaged.zip'; damaged.write_bytes(b'keep evidence')
    damaged.with_name(damaged.name+'.json').write_text('{}')
    second = repository.publish_backup(source, destination, keep=1)
    assert not first.exists() and second.exists()
    assert damaged.exists() and unrelated.exists()
    assert repository.verify_published_backup(second)['encrypted'] is False
    second.write_bytes(b'changed')
    with pytest.raises(ValueError, match='Integritas'):
        repository.verify_published_backup(second)


@pytest.mark.parametrize('problem', ['missing', 'link', 'keep', 'recipient', 'disk'])
def test_publication_invalid_configuration_leaves_no_partial_output(tmp_path, problem):
    source, destination = source_zip(tmp_path)
    options = {}
    if problem == 'missing': destination = tmp_path/'missing'
    if problem == 'link':
        link = tmp_path/'link'; link.symlink_to(destination, target_is_directory=True); destination = link
    if problem == 'keep': options['keep'] = 0
    if problem == 'recipient': options['recipient'] = 'short-key-id'
    if problem == 'disk': options['minimum_free_bytes'] = 10**20
    with pytest.raises(ValueError):
        repository.publish_backup(source, destination, **options)
    assert not list((tmp_path/'repository').glob('.backup-*'))


def test_failed_encryption_removes_private_partial_files_and_redacts_error(tmp_path):
    source, destination = source_zip(tmp_path)
    with patch.object(repository, '_gpg', side_effect=ValueError('failed')), pytest.raises(ValueError):
        repository.publish_backup(source, destination, recipient='A'*40)
    assert not list(destination.iterdir())
    with patch.object(repository.shutil, 'which', return_value=None), pytest.raises(ValueError, match='Instal'):
        repository._gpg([])
    with patch.object(repository.subprocess, 'run') as run, pytest.raises(ValueError) as error:
        run.return_value.returncode = 1
        run.return_value.stderr = b'private key details'
        repository._gpg([])
    assert 'private key' not in str(error.value)


def test_decrypt_and_manifest_refuse_symlinks_and_existing_destination(tmp_path):
    source, destination = source_zip(tmp_path)
    published = repository.publish_backup(source, destination)
    output = tmp_path/'output'; output.write_bytes(b'keep')
    with pytest.raises(ValueError, match='sudah ada'):
        repository.decrypt_backup(published, output)
    link = destination/'alias.zip'; link.symlink_to(published)
    with pytest.raises(ValueError, match='simbolik'):
        repository.verify_published_backup(link)
    with pytest.raises(ValueError): repository.retain_backups(destination, 0)


def test_real_gnupg_encrypt_decrypt_integrity_roundtrip_with_disposable_key(tmp_path):
    executable = shutil.which('gpg')
    if executable is None:
        pytest.skip('Optional GnuPG command is not installed')
    home = tmp_path/'keyring'; home.mkdir(mode=0o700)
    command = [executable, '--homedir', str(home), '--batch', '--pinentry-mode', 'loopback', '--passphrase', '']
    subprocess.run(command + ['--quick-generate-key', 'Synthetic Backup Test', 'rsa2048', 'encr', '0'],
                   check=True, capture_output=True, timeout=60)
    result = subprocess.run([executable, '--homedir', str(home), '--with-colons', '--list-keys'],
                            check=True, capture_output=True)
    fingerprint = next(line.split(':')[9] for line in result.stdout.decode().splitlines() if line.startswith('fpr:'))
    source, destination = source_zip(tmp_path)
    published = repository.publish_backup(source, destination, recipient=fingerprint, homedir=home)
    assert repository.verify_published_backup(published)['encrypted'] is True
    assert published.read_bytes() != source.read_bytes()
    output = tmp_path/'restored.zip'
    repository.decrypt_backup(published, output, homedir=home)
    assert output.read_bytes() == source.read_bytes()
    assert output.stat().st_mode & 0o777 == 0o600
    with patch.object(repository, '_gpg', side_effect=ValueError('failed')), pytest.raises(ValueError):
        repository.decrypt_backup(published, tmp_path/'failed.zip', homedir=home)
    assert not list(tmp_path.glob('.decrypt-*'))
    subprocess.run(['gpgconf', '--homedir', str(home), '--kill', 'gpg-agent'], check=False, capture_output=True)


def test_marker_changed_or_missing_never_deletes_unknown_backups(tmp_path):
    source, destination = source_zip(tmp_path)
    published = repository.publish_backup(source, destination)
    marker = published.with_name(published.name+'.json')
    data = json.loads(marker.read_text()); data['filename'] = '../outside'
    marker.write_text(json.dumps(data))
    repository.retain_backups(destination, 1)
    assert published.exists()
