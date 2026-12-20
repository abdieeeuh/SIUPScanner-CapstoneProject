from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
import pymupdf
from modules.storage_manager import save_draft_documents
from views.scanner import stored_page_references, load_page_preview


def test_multipage_preview_keeps_references_and_one_bounded_image(tmp_path):
    with pymupdf.open() as doc:
        for _ in range(8):doc.new_page(width=1200,height=1600)
        raw=doc.tobytes()
    saved=save_draft_documents(1,str(uuid4()),[('large.pdf',raw)],root=tmp_path)
    with patch('modules.storage_manager.STORAGE_ROOT',tmp_path):
        refs=stored_page_references({'folder_arsip':saved['folder']})
        assert len(refs)==8 and all(isinstance(r,dict) for r in refs)
        preview=load_page_preview(refs[3])
    assert max(preview.size)<=1600
    assert not any(hasattr(value,'getdata') for ref in refs for value in ref.values())
    assert (Path(saved['folder'])/'original_01.pdf').read_bytes()==raw
