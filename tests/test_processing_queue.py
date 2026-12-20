"""Queue policy tests; no runtime/model download."""
import pytest
from modules.processing_queue import ProcessingQueue, record_fingerprint, QueueError


def test_fingerprint_detects_manual_edit_but_not_unrelated_folder_recovery():
    row={'id':1,'uraian_informasi':'PT A','alamat':'Jl. A','tahun':'2015','google_form_status':'DRAFT','folder_arsip':'old'}
    assert record_fingerprint(row)!=record_fingerprint({**row,'alamat':'Jl. Koreksi'})
    assert record_fingerprint(row)==record_fingerprint({**row,'folder_arsip':'new'})
    import hashlib, json
    old_keys = ('id', 'user_id', 'file_sha256', 'uraian_informasi', 'alamat', 'tahun',
                'tingkat_perkembangan', 'google_form_status', 'verification_status',
                'verified_by', 'verified_at', 'updated_at')
    legacy = hashlib.sha256(json.dumps({key:row.get(key) for key in old_keys}, sort_keys=True, default=str).encode()).hexdigest()
    assert record_fingerprint({**row,'row_version':0}) == legacy

@pytest.mark.parametrize('kwargs',[{'max_pending':0},{'max_per_user':0},{'max_running':0},{'lease_seconds':10}])
def test_rejects_invalid_capacity(kwargs):
    with pytest.raises(ValueError):ProcessingQueue(**kwargs)


def test_reject_unknown_mode_and_untrusted_transform_options():
    queue=ProcessingQueue(connection_factory=lambda **kw: None)
    with pytest.raises(QueueError):queue.enqueue(1,1,mode='cloud')
    with pytest.raises(QueueError):queue.enqueue(1,1,options={'shell':'command'})


@pytest.mark.parametrize('mode', ['vision', 'hybrid', 'regex'])
def test_queue_rejects_removed_modes_before_database_access(mode):
    from unittest.mock import Mock
    connection=Mock()
    queue=ProcessingQueue(connection_factory=connection)
    with pytest.raises(QueueError, match='OCR'):
        queue.enqueue(1,1,mode=mode)
    connection.assert_not_called()


def test_ui_enqueues_instead_of_running_ocr_or_ai():
    from unittest.mock import Mock,patch
    from views.scanner import _process
    queue=Mock();queue.enqueue.return_value={'id':42,'status':'QUEUED'}
    state={}
    with patch('modules.processing_queue.ProcessingQueue',return_value=queue),patch('views.scanner.st.session_state',state),patch('views.scanner.flash'),patch('modules.extractor.extract_document') as inference:
        _process(None,{'id':3},{'id':7},'normal',options={'pages':[0],'rotation':90})
    inference.assert_not_called()
    assert queue.enqueue.call_args.args==(7,3)
    assert queue.enqueue.call_args.kwargs['options']['rotation']==90
    assert queue.enqueue.call_args.kwargs['mode']=='ocr'
    assert state['processing_watch:7']==42


def test_worker_reads_validated_originals_and_passes_only_selected_pages(tmp_path):
    import io,json,uuid
    from PIL import Image
    from unittest.mock import patch
    from modules.storage_manager import save_draft_documents
    from modules.processing_worker import process_document, read_original_pages
    image=Image.new('RGB',(80,120),'white');buf=io.BytesIO();image.save(buf,format='PNG')
    saved=save_draft_documents(1,str(uuid.uuid4()),[('page.png',buf.getvalue()),('next.png',buf.getvalue())],root=tmp_path)
    record={'folder_arsip':saved['folder']}
    job={'id':1,'options_json':json.dumps({'pages':[1],'rotation':90,'crop':2,'deskew':False}),'mode':'ocr','preprocessing':'normal'}
    with patch('modules.storage_manager.STORAGE_ROOT',tmp_path),patch('modules.ocr_engine.run_ocr_with_metadata',return_value=('Nama Perusahaan: PT Test','RapidOCR')),patch('modules.extractor.extract_document',return_value=({'uraian_informasi':'PT Test','alamat':'Jl. Test'},{'duration_seconds':.1,'method':'ocr_gemma'})) as extract:
        assert len(read_original_pages(record))==2
        fields,meta,text=process_document(record,job)
    assert fields['uraian_informasi']=='PT Test' and 'Halaman 1' in text
    assert extract.call_args.kwargs=={'mode':'ocr'}
    assert meta['ocr_engines']==['RapidOCR']


def test_empty_ocr_passes_no_page_header_to_gemma():
    from PIL import Image
    from unittest.mock import patch
    from modules.processing_worker import process_document
    job={'id':1,'options_json':'{}','mode':'ocr','preprocessing':'normal'}
    with patch('modules.processing_worker.read_original_pages',return_value=[Image.new('RGB',(80,120))]),patch('modules.ocr_engine.run_ocr_with_metadata',return_value=('', 'RapidOCR')),patch('modules.extractor.extract_document',return_value=({},{})) as extract:
        _,meta,text=process_document({},job)
    assert text=='' and extract.call_args.args[0]==''
    assert meta['ocr_engines']==['RapidOCR']
