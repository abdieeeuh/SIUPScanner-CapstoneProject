"""Frozen numbering rules and migration guards, without network/database work."""
from copy import deepcopy
import pytest
from modules.box_batch_manager import frozen_batch_members
from modules.archive_numbering import WorkflowError


def session(count=2,start=1):
    return {'submission_mode':'BOX_BATCH','batch_id':'batch','batch_initial_file_number':start,'batch_record_count':count}


def test_frozen_members_use_reserved_order_and_preserve_prior_confirmed_records():
    rows=[{'id':4,'provisional_file_number':1,'nomor_berkas':1,'google_form_status':'SUBMISSION_CONFIRMED'},
          {'id':5,'provisional_file_number':2,'nomor_berkas':None,'google_form_status':'BATCH_READY'},
          {'id':6,'provisional_file_number':3,'nomor_berkas':None,'google_form_status':'BATCH_READY'}]
    original=deepcopy(rows)
    assert [r['id'] for r in frozen_batch_members(session(start=2),rows)]==[5,6]
    assert rows==original


@pytest.mark.parametrize('numbers',[[1],[1,1],[1,3],[2,3],[1,2,3]])
def test_missing_duplicate_or_shifted_frozen_number_is_rejected(numbers):
    rows=[{'id':i,'provisional_file_number':number,'google_form_status':'BATCH_READY'} for i,number in enumerate(numbers)]
    with pytest.raises(WorkflowError):frozen_batch_members(session(),rows)


def test_missing_frozen_manifest_is_rejected():
    with pytest.raises(WorkflowError):frozen_batch_members({'submission_mode':'BOX_BATCH'},[])
