"""Real browser fixtures, no Google requests or production submissions."""
from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlencode, urlparse
from unittest.mock import patch
import html
import uuid

import pytest

from modules.browser_submission import BrowserFormClient, BrowserSubmissionSettings
from modules.google_form_handler import LABELS

RECORD = dict(verification_status='TERVERIFIKASI', google_form_status='SUBMISSION_PENDING',
              officer_form_mapping_snapshot='Petugas A', uraian_informasi='PT MAJU & BERSAMA',
              alamat='Jl. Raya Darmo No. 25, Surabaya', tahun='2015', tingkat_perkembangan='BAIK',
              jumlah=1, nomor_boks='00125', provisional_file_number=1)


def question(label, value, mode):
    title=f'<div role="heading">{html.escape(label)} *</div>'
    escaped=html.escape(value,quote=True)
    if label=='Petugas':
        control=f'<div role="listbox" aria-label="Petugas"><div role="option" aria-selected="true" data-value="{escaped}">{escaped}</div></div>'
    elif label in ('TINGKAT PERKEMBANGAN','JUMLAH'):
        control=f'<div role="radiogroup"><div role="radio" aria-label="{escaped}" aria-checked="true" data-value="{escaped}">{escaped}</div></div>'
    else:
        if mode=='mismatch' and label=='ALAMAT':value='WRONG ADDRESS'
        tag='textarea' if label=='ALAMAT' else 'input'
        control=(f'<textarea aria-label="{label}">{html.escape(value)}</textarea>' if tag=='textarea'
                 else f'<input type="text" aria-label="{label}" value="{html.escape(value,quote=True)}">')
    return f'<div role="listitem">{title}{control}</div>'


@contextmanager
def local_form(mode='success'):
    state={'posts':0}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            params=parse_qs(urlparse(self.path).query)
            values=[params.get(str(i),[''])[0] for i in range(8)]
            body=''.join(question(label,value,mode) for label,value in zip(LABELS,values))
            if mode=='captcha':body+='<iframe title="reCAPTCHA" src="about:blank"></iframe>'
            if mode=='unknown':body+='<div role="listitem"><div role="heading">ADDITIONAL REQUIRED FIELD *</div><input required></div>'
            action='/forms/d/e/other/formResponse' if mode=='wrong_destination' else '/forms/d/e/test/formResponse'
            body=f'<html><body><form method="POST" action="{action}">{body}<button type="submit">Kirim</button></form></body></html>'
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body.encode())
        def do_POST(self):
            state['posts']+=1
            self.rfile.read(int(self.headers.get('Content-Length','0')))
            if mode=='uncertain':body='<html><body>Connection failed after submit</body></html>'
            elif mode=='fake_success':body='<html><body>Your response has been recorded.<div role="listitem"><div role="heading">Required *</div><input></div><button>Kirim</button></body></html>'
            else:body='<html><body><div>Your response has been recorded.</div></body></html>'
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body.encode())
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    url=f'http://127.0.0.1:{server.server_port}/forms/d/e/test/viewform'
    def local_url(record):
        from modules.google_form_handler import validate_record
        return url+'?'+urlencode({str(i):value for i,value in enumerate(validate_record(record).values())})
    try:
        with patch('modules.google_form_handler.officer_choices',return_value=('Petugas A',)), patch('modules.browser_submission.form_mapping',return_value={'url':url}),patch('modules.browser_submission.build_prefilled_url',side_effect=local_url):
            yield state
    finally:server.shutdown();server.server_close();thread.join(timeout=3)


def settings(**changes):
    return BrowserSubmissionSettings(enabled=True, executable_path='/usr/bin/chromium', timeout_seconds=1, **changes)


def test_disabled_by_default_and_unverified_rejected_before_browser():
    client=BrowserFormClient(BrowserSubmissionSettings())
    assert not client.available()['available']
    assert client.submit(RECORD,str(uuid.uuid4())).status=='NOT_SENT'
    client=BrowserFormClient(settings())
    assert client.submit({**RECORD,'verification_status':'PERLU_DIPERIKSA'},str(uuid.uuid4())).status=='REJECTED'
    assert client.submit({**RECORD,'google_form_status':'FORM_OPENED'},str(uuid.uuid4())).status=='REJECTED'


def test_actual_browser_reads_eight_fields_and_confirms_once():
    with local_form() as state:
        result=BrowserFormClient(settings()).submit(RECORD,str(uuid.uuid4()))
    assert result.status=='SUBMITTED'
    assert result.method=='BROWSER_CONFIRMED'
    assert result.remote_response_id is None
    assert result.attempted is True
    assert state['posts']==1


@pytest.mark.parametrize('mode',['mismatch','captcha','unknown'])
def test_before_click_problem_never_sends(mode):
    with local_form(mode) as state:
        result=BrowserFormClient(settings()).submit(RECORD,str(uuid.uuid4()))
    assert result.status=='NOT_SENT'
    assert not result.attempted
    assert state['posts']==0


@pytest.mark.parametrize('mode',['uncertain','fake_success','wrong_destination'])
def test_after_click_ambiguity_never_retries(mode):
    with local_form(mode) as state:
        result=BrowserFormClient(settings()).submit(RECORD,str(uuid.uuid4()))
    assert result.status=='UNCERTAIN'
    assert result.attempted
    assert state['posts']==1


def test_invalid_uuid_and_already_confirmed_rejected():
    client=BrowserFormClient(settings())
    assert client.submit(RECORD,'../../x').status=='REJECTED'
    assert client.submit({**RECORD,'google_form_status':'SUBMISSION_CONFIRMED'},str(uuid.uuid4())).status=='REJECTED'


def test_payload_destination_mismatch_is_rejected_before_browser():
    with local_form(),patch('modules.browser_submission.build_prefilled_url',return_value='https://example.org/form'):
        result=BrowserFormClient(settings()).submit(RECORD,str(uuid.uuid4()))
    assert result.status=='REJECTED' and not result.attempted


def test_busy_browser_has_bounded_backpressure_without_click():
    with local_form(),patch('modules.browser_submission._BROWSER_SLOT') as slot:
        slot.acquire.return_value=False
        result=BrowserFormClient(settings()).submit(RECORD,str(uuid.uuid4()))
    assert result.status=='NOT_SENT' and not result.attempted


def test_environment_settings_and_invalid_limits(monkeypatch):
    monkeypatch.setenv('GOOGLE_FORM_BROWSER_ENABLED','true')
    monkeypatch.setenv('GOOGLE_FORM_BROWSER_EXECUTABLE','/usr/bin/chromium')
    monkeypatch.setenv('GOOGLE_FORM_BROWSER_TIMEOUT','15')
    config=BrowserSubmissionSettings.from_env()
    assert config.enabled and config.timeout_seconds==15
    assert BrowserFormClient(config).available()['transport']=='browser'
    with pytest.raises(ValueError):BrowserSubmissionSettings(timeout_seconds=0)
    with pytest.raises(ValueError):BrowserSubmissionSettings(executable_path='relative/chromium')
    assert not BrowserFormClient(BrowserSubmissionSettings(enabled=True,executable_path='/nonexistent/browser')).available()['available']
