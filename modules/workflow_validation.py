"""Boundary validation shared by upload, session preflight, and finalization."""
from pathlib import Path
import re

from modules.archive_numbering import WorkflowError


def validate_session_form(user: dict, box: str) -> None:
    """Fail before collecting a box incompatible with the verified target form."""
    from modules.google_form_handler import form_mapping, officer_choices
    form_mapping()
    if not user.get('google_form_officer') or user['google_form_officer'] not in officer_choices():
        raise WorkflowError('Mapping Petugas belum sesuai Google Form. Hubungi administrator sebelum memulai boks.')
    if not re.fullmatch(r'[0-9]+', box):
        raise WorkflowError('Google Form saat ini hanya menerima nomor boks berupa angka. '
                            'Format asli tidak diubah; koordinasikan dengan pemilik form sebelum memulai.')


def validate_original_record(row: dict) -> None:
    from modules.storage_manager import STORAGE_ROOT, check_storage_consistency
    folder = Path(row.get('folder_arsip') or '').resolve()
    if not folder.is_relative_to(Path(STORAGE_ROOT).resolve()) or not row.get('file_sha256'):
        raise WorkflowError('Dokumen asli atau hash referensi database belum lengkap.')
    issues = check_storage_consistency(folder, draft_id=row.get('draft_id'),
                                      session_id=row.get('archive_session_id'),
                                      document_hash=row.get('file_sha256'))
    if issues:
        raise WorkflowError('Integritas dokumen asli perlu diperiksa sebelum finalisasi boks.')
