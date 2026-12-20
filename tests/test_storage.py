import hashlib
import json
from pathlib import Path
from uuid import uuid4
import pytest
from modules.storage_manager import save_draft_documents, finalize_draft_documents, check_storage_consistency, sanitize


def test_original_preserved_and_finalize_idempotent(tmp_path):
    draft = str(uuid4())
    raw = b'original archival data'
    saved = save_draft_documents('1', draft, [('one.jpg',raw), ('two.pdf', b'%PDF original')], tmp_path)
    manifest = json.loads((Path(saved['folder'])/'metadata.json').read_text())
    assert manifest['documents'][0]['sha256'] == hashlib.sha256(raw).hexdigest()
    assert (Path(saved['folder'])/'original_01.jpg').read_bytes() == raw
    target = finalize_draft_documents('1', draft, '00125', 1, tmp_path)
    assert target == finalize_draft_documents('1', draft, '00125', 1, tmp_path)
    assert (target/'original_02.pdf').read_bytes() == b'%PDF original'
    assert check_storage_consistency(target) == []


def test_same_draft_cannot_replace_original(tmp_path):
    draft = str(uuid4())
    save_draft_documents('1',draft,[('one.jpg',b'first')],tmp_path)
    with pytest.raises(ValueError):
        save_draft_documents('1',draft,[('one.jpg',b'second')],tmp_path)


def test_traversal_and_symlink_rejected(tmp_path):
    assert sanitize('..') not in ('.','..')
    with pytest.raises(ValueError):
        save_draft_documents('../elsewhere',str(uuid4()),[('one.jpg',b'x')],tmp_path)
    outside = tmp_path/'outside'
    outside.mkdir()
    (tmp_path/'drafts').symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        save_draft_documents('1',str(uuid4()),[('one.jpg',b'x')],tmp_path)


def test_hash_mismatch_detected(tmp_path):
    saved = save_draft_documents('1',str(uuid4()),[('one.jpg',b'x')],tmp_path)
    folder = Path(saved['folder'])
    (folder/'original_01.jpg').write_bytes(b'changed')
    assert check_storage_consistency(folder)


def test_legacy_storage_rejects_overwrite_and_unsafe_extension(tmp_path):
    from modules.storage_manager import save_document_file, build_boks_zip_bytes
    args = (b'first', 'jpg', '001', 1, 'PT A', '2015', tmp_path)
    folder, path = save_document_file(*args)
    assert save_document_file(*args)[1] == path
    with pytest.raises(ValueError):
        save_document_file(b'second', *args[1:])
    with pytest.raises(ValueError):
        save_document_file(b'x', '../escape', '1', 1, 'PT A', '2015',tmp_path)
    assert build_boks_zip_bytes('001',tmp_path)


def test_final_folder_collision_does_not_overwrite(tmp_path):
    first, second = str(uuid4()), str(uuid4())
    save_draft_documents('1',first,[('one.jpg',b'A')],tmp_path)
    save_draft_documents('1',second,[('one.jpg',b'B')],tmp_path)
    finalize_draft_documents('1',first,'1',1,tmp_path)
    with pytest.raises(ValueError):
        finalize_draft_documents('1',second,'1',1,tmp_path)


def test_missing_manifest_reported(tmp_path):
    assert check_storage_consistency(tmp_path)


def test_zip_rejects_symlink_escape(tmp_path):
    from modules.storage_manager import build_boks_zip_bytes
    box=tmp_path/'001'
    box.mkdir()
    (tmp_path/'private.txt').write_text('private')
    (box/'escape.txt').symlink_to(tmp_path/'private.txt')
    with pytest.raises(ValueError):
        build_boks_zip_bytes('001',tmp_path)
