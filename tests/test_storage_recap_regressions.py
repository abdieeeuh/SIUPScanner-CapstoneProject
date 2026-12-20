import io
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from modules import storage_manager as storage
from modules import excel_handler as excel


def draft(tmp_path):
    return storage.save_draft_documents(1, str(uuid4()), [('one.png', b'original')], tmp_path)


@pytest.mark.parametrize('mutation', [
    lambda m: {**m, 'documents': []},
    lambda m: {**m, 'draft_id': 'invalid'},
    lambda m: {**m, 'session_id': '../other'},
    lambda m: {**m, 'documents': [{**m['documents'][0], 'size_bytes': 500}]},
    lambda m: {**m, 'documents': m['documents'] * 2},
])
def test_invalid_manifest_rejected(tmp_path, mutation):
    saved = draft(tmp_path)
    folder = Path(saved['folder'])
    (folder/'metadata.json').write_text(json.dumps(mutation(saved['manifest'])))
    assert storage.check_storage_consistency(folder)


def test_unlisted_original_rejected(tmp_path):
    folder = Path(draft(tmp_path)['folder'])
    (folder/'original_02.png').write_bytes(b'untracked')
    assert storage.check_storage_consistency(folder)


def test_box_zip_contains_final_original_manifest_and_recap(tmp_path):
    saved = draft(tmp_path)
    storage.finalize_draft_documents(1, saved['manifest']['draft_id'], '00125', 1, tmp_path)
    recap = storage.boks_excel_path('00125', tmp_path)
    recap.parent.mkdir(parents=True, exist_ok=True)
    recap.write_bytes(b'recap')
    with ZipFile(io.BytesIO(storage.build_boks_zip_bytes('00125', tmp_path))) as archive:
        assert any(name.endswith('original_01.png') for name in archive.namelist())
        assert any(name.endswith('metadata.json') for name in archive.namelist())
        assert any(name.endswith('rekap_00125.xlsx') for name in archive.namelist())


def record():
    return {'petugas': 'A', 'uraian_informasi': 'PT A', 'alamat': 'Jalan A',
            'tahun': '2015', 'tingkat_perkembangan': 'BAIK', 'jumlah': 1,
            'nomor_boks': '00125', 'nomor_berkas': 1, 'folder_arsip': '/original',
            'google_form_status': 'SUBMISSION_CONFIRMED'}


def test_recap_header_only_not_valid(tmp_path):
    path = tmp_path/'recap.xlsx'
    excel.rebuild_excel_from_records([], path)
    assert not excel.validate_recap(path, [record()], box_number='00125')


def test_recap_compares_actual_metadata_and_identity(tmp_path):
    path = tmp_path/'recap.xlsx'
    rows = [record()]
    excel.rebuild_excel_from_records(rows, path)
    assert excel.validate_recap(path, rows, box_number='00125')
    assert not excel.validate_recap(path, [{**record(), 'alamat': 'different'}])
    assert not excel.validate_recap(path, rows, box_number='125')
    assert not excel.validate_recap(path, rows * 2)
    assert not excel.validate_recap(path, [{**record(), 'google_form_status': 'VERIFIED'}])


def test_manifest_references_must_match_database(tmp_path):
    saved = draft(tmp_path)
    folder = Path(saved['folder'])
    assert not storage.check_storage_consistency(folder, draft_id=saved['manifest']['draft_id'],
                                                session_id=1, document_hash=saved['document_hash'])
    assert storage.check_storage_consistency(folder, session_id=2)
    assert storage.check_storage_consistency(folder, draft_id=str(uuid4()))
    assert storage.check_storage_consistency(folder, document_hash='0' * 64)


def test_orphan_report_is_read_only_and_covers_missing_folder(tmp_path):
    saved = draft(tmp_path)
    folder = Path(saved['folder'])
    original = (folder/'original_01.png').read_bytes()
    assert storage.find_orphan_documents([], tmp_path)[0]['status'] == 'ORPHAN'
    assert not storage.find_orphan_documents([{'folder_arsip': str(folder)}], tmp_path)
    (folder/'original_01.png').write_bytes(b'changed')
    assert storage.find_orphan_documents([{'folder_arsip': str(folder)}], tmp_path)[0]['status'] == 'INVALID'
    assert storage.find_orphan_documents([{'folder_arsip': str(tmp_path/'missing')}], tmp_path)[-1]['status'] == 'MISSING_OR_OUTSIDE_ROOT'
    assert original == b'original'
    assert (folder/'original_01.png').read_bytes() == b'changed'


def test_recap_bytes_corruption_duplicate_and_formula_fail_closed(tmp_path):
    from openpyxl import load_workbook
    path = tmp_path/'recap.xlsx'
    excel.rebuild_excel_from_records([record()], path)
    assert excel.validate_recap(path.read_bytes(), [record()])
    assert not excel.validate_recap(b'not a workbook')
    workbook = load_workbook(path)
    workbook.active.append([cell.value for cell in workbook.active[2]])
    workbook.save(path)
    assert not excel.validate_recap(path)
    workbook.active.delete_rows(3)
    workbook.active['B2'] = '=1+1'
    workbook.save(path)
    assert not excel.validate_recap(path)
    workbook.close()


def test_zip_fails_for_tampered_final_original(tmp_path):
    saved = draft(tmp_path)
    folder = storage.finalize_draft_documents(1, saved['manifest']['draft_id'], '00125', 1, tmp_path)
    (folder/'original_01.png').write_bytes(b'tampered')
    with pytest.raises(ValueError):
        storage.build_boks_zip_bytes('00125', tmp_path)


def test_save_retry_does_not_repair_a_different_identity_silently(tmp_path):
    saved = draft(tmp_path)
    folder = Path(saved['folder'])
    metadata = {**saved['manifest'], 'session_id': '2'}
    (folder/'metadata.json').write_text(json.dumps(metadata))
    with pytest.raises(ValueError):
        storage.save_draft_documents(1, saved['manifest']['draft_id'], [('one.png', b'original')], tmp_path)
    assert json.loads((folder/'metadata.json').read_text())['session_id'] == '2'


def test_orphan_scan_reports_partial_original_without_manifest(tmp_path):
    saved = draft(tmp_path)
    folder = Path(saved['folder'])
    (folder/'metadata.json').unlink()
    result = storage.find_orphan_documents([], tmp_path)
    assert result[0]['status'] == 'ORPHAN' and result[0]['findings']
    assert (folder/'original_01.png').read_bytes() == b'original'


def test_saved_originals_are_private(tmp_path):
    folder = Path(draft(tmp_path)['folder'])
    assert (folder/'original_01.png').stat().st_mode & 0o777 == 0o600
