from unittest.mock import patch
import pytest

from scripts import scheduled_backup


def test_schedule_refuses_running_application_environment(monkeypatch):
    monkeypatch.setenv('ARSIP_MAINTENANCE', 'false')
    with pytest.raises(ValueError, match='maintenance'):
        scheduled_backup.main()


def test_schedule_requires_encryption_and_publishes_verified_operator_destination(monkeypatch, tmp_path):
    for key, value in {'ARSIP_MAINTENANCE':'true', 'BACKUP_REPOSITORY':str(tmp_path),
        'BACKUP_STAGING':str(tmp_path), 'BACKUP_ADMIN_ID':'1', 'BACKUP_GPG_RECIPIENT':''}.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match='Fingerprint'):
        scheduled_backup.main()
    monkeypatch.setenv('BACKUP_GPG_RECIPIENT', 'A' * 40)
    with (patch.object(scheduled_backup, 'write_full_backup_zip', return_value=tmp_path/'source.zip') as create,
          patch.object(scheduled_backup, 'publish_backup') as publish,
          patch.object(scheduled_backup, 'disk_capacity')):
        scheduled_backup.main()
    assert create.call_args.kwargs['admin_user_id'] == 1
    assert publish.call_args.kwargs['recipient'] == 'A' * 40
