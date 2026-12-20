import json
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch
import pytest
from modules.google_form_handler import build_prefilled_url, validate_record, copy_payload

RECORD = dict(petugas='Petugas A', officer_form_mapping_snapshot='Petugas A', uraian_informasi='PT MAJU & BERSAMA', alamat='Jl. Raya Darmo No. 25, Surabaya', tahun='2015', tingkat_perkembangan='BAIK', jumlah=1, nomor_boks='00125', provisional_file_number=1)

@pytest.fixture(autouse=True)
def mapping():
    with patch('modules.google_form_handler.officer_choices', return_value=('Petugas A',)):
        yield

def test_eight_actual_fields_and_encoding():
    qs = parse_qs(urlparse(build_prefilled_url(RECORD)).query)
    assert qs['entry.1770501184'] == ['Petugas A']
    assert qs['entry.1412836098'] == ['PT MAJU & BERSAMA']
    assert qs['entry.1334159582'] == ['00125']
    assert len([k for k in qs if k.startswith('entry.')]) == 8

@pytest.mark.parametrize('change', [dict(alamat=''), dict(uraian_informasi=''), dict(jumlah=5), dict(tahun='-'), dict(tingkat_perkembangan='ASLI'), dict(officer_form_mapping_snapshot=None), dict(officer_form_mapping_snapshot='unverified'), dict(provisional_file_number=None), dict(nomor_boks='BOX125')])
def test_invalid_never_produces_final_link(change):
    with pytest.raises(ValueError):
        validate_record({**RECORD, **change})

def test_missing_configuration_blocks_link(tmp_path):
    p=tmp_path/'mapping.json';p.write_text(json.dumps({'url':'https://docs.google.com/forms/d/e/test/viewform','entries':{}}))
    with pytest.raises(ValueError):
        build_prefilled_url(RECORD, mapping_path=p)

def test_copy_fallback_contains_only_form_fields():
    value=copy_payload(RECORD)
    assert 'PT MAJU & BERSAMA' in value
    assert 'FOLDER_ARSIP' not in value
