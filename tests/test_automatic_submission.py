"""Authorized automation contracts; every HTTP response is synthetic and signed."""
import hashlib
import hmac
import json
import secrets
from unittest.mock import Mock, patch
import uuid

import pytest
import requests

from modules.automatic_submission import AutomaticFormClient, AutoSubmissionSettings, canonical_payload

SECRET = secrets.token_urlsafe(40)
ENDPOINT = 'https://script.google.com/macros/s/TEST_DEPLOYMENT/exec'
KEY = str(uuid.uuid4())
RECORD = dict(verification_status='TERVERIFIKASI', officer_form_mapping_snapshot='Petugas Test', uraian_informasi='PT TEST & PARTNER', alamat='Jl. Test No. 1', tahun='2015', tingkat_perkembangan='BAIK', jumlah=1, nomor_boks='00125', provisional_file_number=1)


@pytest.fixture(autouse=True)
def valid_mapping():
    with patch('modules.google_form_handler.officer_choices',return_value=('Petugas Test',)):
        yield


def signed_response(request, status='SUBMITTED', response_id='real-response-id', **changes):
    body=json.loads(request['body'])
    data=dict(version=1,status=status,idempotency_key=body['idempotency_key'],payload_hash=body['payload_hash'],request_nonce=body['nonce'],remote_response_id=response_id)
    data.update(changes)
    raw=json.dumps(data,separators=(',',':'))
    return {'body':raw,'signature':hmac.new(SECRET.encode(),raw.encode(),hashlib.sha256).hexdigest()}


def client_with_session():
    session=Mock()
    return AutomaticFormClient(AutoSubmissionSettings(True,ENDPOINT,SECRET,10),session=session),session


def test_signed_submission_only_eight_fields_and_real_receipt():
    client,session=client_with_session()
    def respond(*args,**kwargs):
        response=Mock(status_code=200)
        response.json.return_value=signed_response(kwargs['json'])
        return response
    session.post.side_effect=respond
    result=client.submit(RECORD,KEY)
    assert result.status=='SUBMITTED' and result.remote_response_id=='real-response-id'
    body=json.loads(session.post.call_args.kwargs['json']['body'])
    assert len(body['payload'])==8 and body['payload']['NOMOR BOKS']=='00125'
    assert 'FOLDER_ARSIP' not in body['payload']
    assert session.post.call_args.kwargs['allow_redirects'] is False


def test_timeout_looks_up_status_without_second_submit():
    client,session=client_with_session()
    calls=[]
    def respond(*args,**kwargs):
        action=json.loads(kwargs['json']['body'])['action'];calls.append(action)
        if action=='submit':raise requests.Timeout('private text')
        response=Mock(status_code=200);response.json.return_value=signed_response(kwargs['json'])
        return response
    session.post.side_effect=respond
    assert client.submit(RECORD,KEY).status=='SUBMITTED'
    assert calls==['submit','status']


def test_ambiguous_network_failure_never_claims_success_or_retries_submission():
    client,session=client_with_session();session.post.side_effect=requests.ConnectionError('private token')
    result=client.submit(RECORD,KEY)
    assert result.status=='UNCERTAIN' and result.remote_response_id is None
    assert session.post.call_count==2 and 'private' not in result.message


@pytest.mark.parametrize('change',[dict(remote_response_id=None),dict(idempotency_key=str(uuid.uuid4())),dict(payload_hash='0'*64),dict(request_nonce='other')])
def test_invalid_receipt_is_uncertain(change):
    client,session=client_with_session()
    def respond(*args,**kwargs):
        response=Mock(status_code=200);response.json.return_value=signed_response(kwargs['json'],**change)
        return response
    session.post.side_effect=respond
    assert client.submit(RECORD,KEY).status=='UNCERTAIN'


def test_signature_tamper_rejected():
    client,session=client_with_session()
    response=Mock(status_code=200);response.json.return_value={'body':'{}','signature':'0'*64};session.post.return_value=response
    assert client.submit(RECORD,KEY).status=='UNCERTAIN'


def test_content_service_redirect_get_only_to_google_response_host():
    client,session=client_with_session()
    first=Mock(status_code=302,headers={'Location':'https://script.googleusercontent.com/macros/echo?user_content_key=test'})
    def respond(*args,**kwargs):
        body=session.post.call_args.kwargs['json'];response=Mock(status_code=200);response.json.return_value=signed_response(body);return response
    session.post.return_value=first;session.get.side_effect=respond
    assert client.submit(RECORD,KEY).status=='SUBMITTED'
    assert 'json' not in session.get.call_args.kwargs and 'data' not in session.get.call_args.kwargs


def test_redirect_to_other_host_never_receives_metadata():
    client,session=client_with_session()
    session.post.return_value=Mock(status_code=302,headers={'Location':'https://example.com/steal'})
    assert client.submit(RECORD,KEY).status=='UNCERTAIN'
    session.get.assert_not_called()


def test_disabled_and_unverified_never_send():
    session=Mock();client=AutomaticFormClient(AutoSubmissionSettings(),session=session)
    assert client.submit(RECORD,KEY).status=='UNAVAILABLE'
    session.post.assert_not_called()
    client,session=client_with_session()
    with pytest.raises(ValueError):client.submit({**RECORD,'verification_status':'DRAFT'},KEY)
    session.post.assert_not_called()


@pytest.mark.parametrize('url',['https://example.com/exec','http://script.google.com/macros/s/x/exec','https://script.google.com/macros/s/x/exec?token=x','https://user:pw@script.google.com/macros/s/x/exec'])
def test_endpoint_configuration_rejects_unexpected_hosts(url):
    with pytest.raises(ValueError):AutoSubmissionSettings(True,url,SECRET)


def test_payload_hash_stable_and_preserves_unicode():
    payload,sha=canonical_payload({**RECORD,'uraian_informasi':'PT ÉKA'})
    assert payload['JENIS ARSIP / URAIAN INFORMASI']=='PT ÉKA' and len(sha)==64


@pytest.mark.parametrize('scenario',['success','submit_crash','receipt_store_crash','changed_payload'])
def test_apps_script_durable_idempotency_under_local_mock(scenario):
    """Execute actual bridge source in Node VM with local Forms/Sheets mocks."""
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which('node'):
        pytest.skip('Node unavailable for Apps Script contract harness')
    payload,sha=canonical_payload(RECORD)
    script=Path(__file__).resolve().parents[1]/'integrations/google_forms/Code.gs'
    harness=r'''
const fs=require('fs'),vm=require('vm'),crypto=require('crypto');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const rows=[['idempotency_key','payload_hash','state','response_id','created_at','updated_at']];
let submits=0;
const sheet={
 getLastRow:()=>rows.length,
 appendRow:r=>rows.push(r),
 getRange:(r,c,n=1,m=1)=>({
  getValue:()=>rows[r-1][c-1],
  getValues:()=>rows.slice(r-1,r-1+n).map(v=>v.slice(c-1,c-1+m)),
  setValues:values=>{if(input.scenario==='receipt_store_crash')throw Error('crash'); values.forEach((row,i)=>row.forEach((v,j)=>{rows[r-1+i][c-1+j]=v}));},
  createTextFinder:key=>({matchEntireCell(){return this},matchCase(){return this},findNext(){let index=rows.findIndex((row,i)=>i>=r-1&&row[0]===key);return index<0?null:{getRow:()=>index+1}}})
 })
};
const labels=['Petugas','JENIS ARSIP / URAIAN INFORMASI','ALAMAT','TAHUN','TINGKAT PERKEMBANGAN','JUMLAH','NOMOR BOKS','NOMOR BERKAS'];
const choices={'Petugas':['Petugas Test'],'TINGKAT PERKEMBANGAN':['BAIK','RUSAK','SOBEK'],'JUMLAH':['1']};
const items=labels.map(label=>{
 const q={createResponse:value=>({value})};
 if(choices[label])q.getChoices=()=>choices[label].map(v=>({getValue:()=>v}));
 return {getTitle:()=>label==='JUMLAH'?'JUMLAH ':label,getType:()=>choices[label]?'LIST':label==='ALAMAT'?'PARAGRAPH_TEXT':'TEXT',asListItem:()=>q,asTextItem:()=>q,asParagraphTextItem:()=>q};
});
const props={FORM_ID:'owner-id',EXPECTED_PUBLISHED_FORM_ID:'TEST_PUBLIC',LEDGER_SPREADSHEET_ID:'ledger',AUTO_SUBMIT_ENABLED:'true',SHARED_SECRET:input.secret};
const context={
 PropertiesService:{getScriptProperties:()=>({getProperty:k=>props[k]})},
 Utilities:{Charset:{UTF_8:'utf8'},DigestAlgorithm:{SHA_256:'sha256'},computeHmacSha256Signature:(s,k)=>[...crypto.createHmac('sha256',k).update(s).digest()],computeDigest:(_,s)=>[...crypto.createHash('sha256').update(s).digest()]},
 ContentService:{MimeType:{JSON:'json'},createTextOutput:text=>({text,setMimeType(){return this}})},
 LockService:{getScriptLock:()=>({tryLock:()=>true,releaseLock:()=>{}})},
 SpreadsheetApp:{openById:()=>({getSheetByName:()=>sheet}),flush:()=>{}},
 FormApp:{openById:()=>({getPublishedUrl:()=> 'https://docs.google.com/forms/d/e/TEST_PUBLIC/viewform',isAcceptingResponses:()=>true,getItems:()=>items,createResponse:()=>({withItemResponse(){return this},submit(){submits++;if(input.scenario==='submit_crash')throw Error('crash');return{getId:()=> 'real-response-'+submits}}})})}
};
vm.createContext(context);vm.runInContext(fs.readFileSync(input.script,'utf8'),context);
function request(action,hash=input.sha){
 const body=JSON.stringify({version:1,action,idempotency_key:input.key,payload_hash:hash,nonce:'a'.repeat(32),issued_at:Math.floor(Date.now()/1000),payload:input.payload});
 const signature=crypto.createHmac('sha256',input.secret).update(body).digest('hex');
 const envelope=JSON.parse(context.doPost({postData:{contents:JSON.stringify({body,signature})}}).text);
 const result=JSON.parse(envelope.body);
 if(envelope.signature!==crypto.createHmac('sha256',input.secret).update(envelope.body).digest('hex'))throw Error('bad response signature');
 return result;
}
const first=request('submit');const second=request('submit',input.scenario==='changed_payload'?'0'.repeat(64):input.sha);const lookup=request('status');
process.stdout.write(JSON.stringify({submits,first,second,lookup,rows}));
'''
    result=subprocess.run(['node','-e',harness],input=json.dumps(dict(secret=SECRET,key=KEY,payload=payload,sha=sha,script=str(script),scenario=scenario)),text=True,capture_output=True,check=True)
    output=json.loads(result.stdout)
    assert output['submits']==1
    if scenario=='success':
        assert output['first']['status']==output['second']['status']==output['lookup']['status']=='SUBMITTED'
        assert output['lookup']['remote_response_id']=='real-response-1'
    elif scenario=='changed_payload':
        assert output['second']['status']=='REJECTED'
    else:
        assert output['first']['status']==output['second']['status']==output['lookup']['status']=='UNCERTAIN'
        assert output['rows'][1][2]=='SENDING'
