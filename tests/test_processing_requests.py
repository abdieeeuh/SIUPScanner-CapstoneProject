"""Upload scheduling must survive queue saturation and Streamlit reruns."""
from contextlib import contextmanager
from unittest.mock import Mock, patch

from modules.processing_queue import ProcessingQueue, record_fingerprint


def test_record_version_invalidates_even_same_second_same_text_result():
    row = {'id': 1, 'uraian_informasi': 'PT A', 'row_version': 0}
    assert record_fingerprint(row) != record_fingerprint({**row, 'row_version': 2})


def test_upload_requests_processing_in_same_draft_transaction():
    from views.scanner import _add_groups
    service = Mock()
    service.create_draft.return_value = {'id': 7}
    with (patch('views.scanner.st.session_state', {}), patch('views.scanner.flash'),
          patch('modules.preprocessor.validate_document'),
          patch('modules.storage_manager.save_draft_documents', return_value={'folder': 'safe', 'document_hash': 'hash'})):
        _add_groups(service, {'id': 1}, {'id': 2}, [('page.png', b'image')], [1])
    assert service.create_draft.call_args.kwargs['auto_process'] is True


def test_saturated_request_returns_persistent_deferred_status_without_new_job():
    queue = ProcessingQueue(connection_factory=Mock())
    cur = Mock()
    @contextmanager
    def transaction():
        yield cur
    queue.service._transaction = transaction
    queue.service._locked_record = Mock(return_value=(
        {'id': 1}, {'status': 'ACTIVE'}, {'id': 4, 'google_form_status': 'DRAFT'}))
    queue._scheduler = Mock()
    queue._promote_requests = Mock(return_value=0)
    with patch('modules.processing_requests.persist_request') as persist:
        result = queue.request(4, 1)
    persist.assert_called_once()
    assert result['status'] == 'DEFERRED' and result['record_id'] == 4
