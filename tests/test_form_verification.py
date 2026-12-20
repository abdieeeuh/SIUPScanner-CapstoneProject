import json
from unittest.mock import Mock,patch
import pytest
from migrations.verify_google_form import verify
from modules.google_form_handler import form_mapping


def test_verified_options_cached_privately_without_printing_identities(tmp_path,monkeypatch,capsys):
    mapping=form_mapping();fields=[]
    for label,entry in mapping['entries'].items():
        fields.append([0,label,None,0,[[int(entry[6:]),[['Private officer value',None]]]]])
    path=tmp_path/'private.json';monkeypatch.setenv('GOOGLE_FORM_OFFICERS_PATH',str(path))
    response=Mock(text='<script>FB_PUBLIC_LOAD_DATA_ = '+json.dumps([None,[None,fields]])+';</script>')
    with patch('migrations.verify_google_form.requests.get',return_value=response) as get:
        verify()
    assert json.loads(path.read_text())['choices']==['Private officer value']
    assert path.stat().st_mode & 0o777==0o600
    assert 'Private officer value' not in capsys.readouterr().out
    assert get.call_args.kwargs=={'timeout':30}


def test_changed_identifier_refuses_refresh(tmp_path,monkeypatch):
    monkeypatch.setenv('GOOGLE_FORM_OFFICERS_PATH',str(tmp_path/'private.json'))
    response=Mock(text='<script>FB_PUBLIC_LOAD_DATA_ = [null,[null,[]]];</script>')
    with patch('migrations.verify_google_form.requests.get',return_value=response),pytest.raises(ValueError,match='berubah'):
        verify()
    assert not (tmp_path/'private.json').exists()


def test_verifier_loads_private_env_before_choosing_cache_path(tmp_path,monkeypatch):
    mapping=form_mapping()
    fields=[[0,label,None,0,[[int(entry[6:]),[['Private officer',None]]]]] for label,entry in mapping['entries'].items()]
    response=Mock(text='<script>FB_PUBLIC_LOAD_DATA_ = '+json.dumps([None,[None,fields]])+';</script>')
    old=tmp_path/'old.json';configured=tmp_path/'configured.json'
    monkeypatch.setenv('GOOGLE_FORM_OFFICERS_PATH',str(old))
    def read_private_env(*args,**kwargs):monkeypatch.setenv('GOOGLE_FORM_OFFICERS_PATH',str(configured))
    with patch('dotenv.load_dotenv',side_effect=read_private_env),patch('migrations.verify_google_form.requests.get',return_value=response):verify()
    assert configured.exists() and not old.exists()
