import pytest
from modules.db_manager import delete_arsip_record, insert_arsip_record, update_arsip_record


def test_legacy_insert_cannot_bypass_confirmation_sequence():
    with pytest.raises(ValueError,match='ArchiveService'):
        insert_arsip_record({})


def test_legacy_delete_does_not_erase_existing_archives():
    assert delete_arsip_record(1)[0] is False


def test_legacy_edit_requires_explicit_admin():
    assert update_arsip_record(1, {'uraian_informasi':'X'})[0] is False
