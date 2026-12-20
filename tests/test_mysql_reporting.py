"""Preserve existing reporting, legacy reconciliation and loan features on real SQL."""
import io
import os
import uuid
from datetime import date,timedelta
import pandas as pd
import pymupdf
import pytest
from modules import db_manager as db
from modules.pdf_reporter import build_boks_label_pdf,build_berita_acara_pdf

pytestmark=pytest.mark.skipif(os.getenv('ARSIP_MYSQL_TEST')!='1',reason='Dedicated local DB disabled')

@pytest.fixture
def legacy():
    assert db.MYSQL_DATABASE=='arsip_test' and db.MYSQL_PORT==13306
    key=uuid.uuid4().hex[:16];box='legacy_'+key
    with db.get_connection() as c,c.cursor() as q:
        q.execute("INSERT INTO users(username,full_name,password_hash,role) VALUES(%s,'Petugas Test','unused','admin')",('rep_'+key,))
        uid=q.lastrowid
        q.executemany('INSERT INTO arsip_siup(user_id,petugas,uraian_informasi,alamat,tahun,tingkat_perkembangan,nomor_boks,nomor_berkas,ocr_text,file_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',[
            (uid,'Petugas Test',f'PT TEST {i}','Jl. Raya Test No. 1','2015' if i%2 else '2016','BAIK' if i%3 else 'SOBEK',box,i,'Nama Perusahaan: PT TEST OCR','a'*64 if i==1 else None) for i in range(1,502)])
        c.commit()
    try:yield uid,box
    finally:
        with db.get_connection() as c,c.cursor() as q:
            q.execute('DELETE FROM peminjaman_arsip WHERE arsip_id IN (SELECT id FROM arsip_siup WHERE user_id=%s)',(uid,))
            q.execute('DELETE FROM arsip_siup WHERE user_id=%s',(uid,));q.execute('DELETE FROM archive_sessions WHERE assigned_user_id=%s',(uid,));q.execute('DELETE FROM audit_logs WHERE user_id=%s',(uid,));q.execute('DELETE FROM users WHERE id=%s',(uid,));c.commit()


def test_export_more_than_500_and_search_and_duplicate_warnings(legacy):
    uid,box=legacy
    assert db.mysql_online()
    assert db.get_mysql_record_count(box)==501
    assert db.get_mysql_next_berkas_number(box)==502
    assert len(db.get_arsip_records(box))==501
    assert len(db.get_arsip_df(box))==501
    assert len(db.get_arsip_records(box,limit=2))==2
    assert len(db.get_arsip_df(box,limit=2))==2
    row=db.get_arsip_records(box,limit=1)[0]
    assert db.get_arsip_by_id(row['id'])['nomor_boks']==box
    assert db.check_mysql_duplicate(box,'PT TEST 1','2015')
    assert not db.check_mysql_duplicate(box,'','2015')
    matches=db.find_similar_or_file_duplicates('PT TEST 1','2015','a'*64)
    assert any(m['type']=='file_exact' for m in matches)
    assert db.search_arsip_fulltext('OCR',box)[0]['ocr_snippet']
    assert db.search_arsip_fulltext('')==[]
    assert db.search_arsip_fulltext("' OR 1=1 --",box)==[]
    assert db.get_archive_analytics()['total']>=501
    db.log_audit(uid,'test','REPORT_TEST',box,'Synthetic report test')
    assert db.get_audit_logs(action_filter='REPORT_TEST')[0]['target']==box
    assert db.get_audit_logs(limit=1)


def test_pdf_paginate_and_does_not_lose_last_record(legacy):
    _,box=legacy
    rows=db.get_arsip_records(box)[:80]
    for raw in (build_boks_label_pdf(box,rows),build_berita_acara_pdf(box,rows,'Petugas Test'),build_boks_label_pdf(box,[]),build_berita_acara_pdf(box,[],'Petugas Test')):
        with pymupdf.open(stream=raw,filetype='pdf') as doc:
            assert len(doc)>=1
            text='\n'.join(p.get_text() for p in doc)
            assert box[:8] in text
            if len(doc)>1:assert rows[-1]['uraian_informasi'] in text


def test_legacy_edit_preserves_history_and_loans_roundtrip(legacy):
    uid,box=legacy
    row=db.get_arsip_records(box,limit=1)[0]
    fields={'petugas':'Petugas Test','uraian_informasi':'PT CORRECTED','alamat':'Jl. Koreksi','tahun':'2015','jumlah':1,'tingkat_perkembangan':'RUSAK'}
    assert db.update_arsip_record(row['id'],fields,uid)[0]
    assert db.get_arsip_by_id(row['id'])['uraian_informasi']=='PT CORRECTED'
    assert not db.update_arsip_record(row['id'],{**fields,'tahun':'n/a'},uid)[0]
    assert not db.create_peminjaman(row['id'],'','Unit','Petugas Test',date.today().isoformat())[0]
    assert db.create_peminjaman(row['id'],'Peminjam Test','Unit','Petugas Test',(date.today()-timedelta(days=1)).isoformat())[0]
    assert not db.create_peminjaman(row['id'],'Peminjam Test','Unit','Petugas Test',date.today().isoformat())[0]
    loan=next(r for r in db.list_peminjaman('DIPINJAM') if r['arsip_id']==row['id'])
    assert loan['status_display']=='TERLAMBAT'
    assert db.mark_peminjaman_returned(loan['id'])[0]
    assert not db.mark_peminjaman_returned(loan['id'])[0]
    assert any(r['id']==loan['id'] for r in db.list_peminjaman('DIKEMBALIKAN'))


def test_administrator_legacy_import_is_unreconciled_and_idempotent(legacy):
    uid,box=legacy
    frame=pd.DataFrame([{'PETUGAS':'Petugas Test','NAMA PERUSAHAAN':'PT IMPORT TEST','ALAMAT':'Jl. Import','TAHUN':'2015','NOMOR BOKS':box,'NOMOR BERKAS':'502','JUMLAH':'1','KONDISI':'BAIK'}])
    buf=io.BytesIO();frame.to_excel(buf,index=False)
    assert not db.import_excel_records(buf.getvalue())[0]
    ok,inserted,_,msg=db.import_excel_records(buf.getvalue(),user_id=uid)
    assert ok,msg
    assert inserted==1
    assert db.get_arsip_records(box,limit=1)[0]['google_form_status']=='LEGACY_UNRECONCILED'
    assert db.import_excel_records(buf.getvalue(),user_id=uid)[1]==0


def test_duplicate_hints_across_boxes_without_exposing_metadata(legacy):
    from modules.archive_session_manager import ArchiveService
    uid,box=legacy
    service=ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None)
    session=service.start_session(uid,box+'_new','2015')
    row=service.create_draft(session['id'],uid,str(uuid.uuid4()),document_hash='a'*64)
    hints=service.duplicate_hints(row['id'],uid)
    assert hints=={'exact_files':1,'similar_metadata':0}
    service.save_corrections(row['id'],uid,'PT TEST 1','Jl. Different','2015','BAIK')
    assert service.duplicate_hints(row['id'],uid)['similar_metadata']==0
    service.save_corrections(row['id'],uid,'PT TEST 1','Jl. Raya Test No. 1','2015','BAIK')
    assert service.duplicate_hints(row['id'],uid)['similar_metadata']==1
