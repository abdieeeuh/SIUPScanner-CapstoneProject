"""Regression: stale browser tabs must never overwrite newer human edits."""
import pytest

from modules.archive_numbering import WorkflowError
from tests import test_workflow as legacy_workflow


@pytest.fixture
def workflow():
    case = legacy_workflow.WorkflowTests()
    case.setUp()
    try:
        yield case
    finally:
        case.tearDown()


def test_old_tab_cannot_save_or_verify_after_newer_correction(workflow):
    session = workflow.start()
    row = workflow.draft(session)
    version = row.get('row_version', 0)
    saved = workflow.service.save_corrections(row['id'], 1, 'PT BARU', 'Jl. Baru',
                                             '2016', 'BAIK', expected_version=version)
    assert saved['row_version'] == version + 1
    for method in (workflow.service.save_corrections, workflow.service.verify_record):
        with pytest.raises(WorkflowError, match='tab|versi'):
            method(row['id'], 1, 'PT LAMA', 'Jl. Lama', '2015', 'SOBEK', expected_version=version)
    assert workflow.service.records(session['id'], 1)[0]['uraian_informasi'] == 'PT BARU'


def test_unchanged_autosave_preserves_verification_and_version(workflow):
    session = workflow.start()
    row = workflow.verified(session)
    saved = workflow.service.save_corrections(row['id'], 1, row['uraian_informasi'], row['alamat'],
                                             row['tahun'], row['tingkat_perkembangan'],
                                             expected_version=row.get('row_version', 0))
    assert saved['row_version'] == row['row_version']
    assert saved['verification_status'] == 'TERVERIFIKASI'


def test_correction_audit_contains_before_and_after(workflow):
    import json
    import sqlite3
    row = workflow.draft(workflow.start())
    workflow.service.save_corrections(row['id'], 1, 'PT KOREKSI', 'Jl. Baru', '2016', 'RUSAK')
    with sqlite3.connect(workflow.path) as conn:
        detail = conn.execute("SELECT detail FROM audit_logs WHERE action='CORRECTIONS_SAVED'").fetchone()[0]
    payload = json.loads(detail)
    assert payload['before']['uraian_informasi'] == ''
    assert payload['after']['uraian_informasi'] == 'PT KOREKSI'


def test_session_preflight_rejects_invalid_form_mapping_before_insert(workflow):
    from modules.archive_session_manager import ArchiveService
    def reject(user, box):
        raise WorkflowError('Mapping Petugas belum sesuai Google Form')
    service = ArchiveService(workflow.factory, session_validator=reject)
    with pytest.raises(WorkflowError, match='Mapping'):
        service.start_session(1, '00125', '2015')
    assert service.sessions(1) == []


def test_identical_original_requires_recorded_human_exception(workflow):
    import uuid
    session = workflow.start()
    first = workflow.service.create_draft(session['id'], 1, str(uuid.uuid4()), document_hash='a' * 64)
    second = workflow.service.create_draft(session['id'], 1, str(uuid.uuid4()), document_hash='a' * 64)
    with pytest.raises(WorkflowError, match='duplikat'):
        workflow.service.verify_record(second['id'], 1, 'PT A', 'Jl. A', '2015', 'BAIK')
    reviewed = workflow.service.review_duplicate(second['id'], 1, 'Dua hardfile fisik berbeda, foto telah diperiksa',
                                                 expected_version=second['row_version'])
    saved = workflow.service.verify_record(second['id'], 1, 'PT A', 'Jl. A', '2015', 'BAIK',
                                            expected_version=reviewed['row_version'])
    assert saved['verification_status'] == 'TERVERIFIKASI'
    assert first['nomor_berkas'] is None
