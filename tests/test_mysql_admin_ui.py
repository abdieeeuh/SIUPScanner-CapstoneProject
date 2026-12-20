"""Administrative/secondary Streamlit pages with real local SQL fixtures."""
import os
from pathlib import Path
import uuid
from unittest.mock import patch
import pytest
from modules import auth_manager as auth,db_manager as db
from modules.archive_session_manager import ArchiveService

pytestmark=pytest.mark.skipif(os.getenv('ARSIP_MYSQL_TEST')!='1',reason='Dedicated local DB disabled')

@pytest.fixture
def admin_fixture():
    assert db.MYSQL_DATABASE=='arsip_test' and db.MYSQL_PORT==13306
    key=uuid.uuid4().hex[:12];ids=[]
    with db.get_connection() as c,c.cursor() as q:
        for suffix,role in (('admin','admin'),('officer','petugas')):
            q.execute('INSERT INTO users(username,full_name,password_hash,role,google_form_officer) VALUES(%s,%s,%s,%s,%s)',('ad_'+key+suffix,'Petugas Test '+suffix,'unused',role,'Petugas Uji'))
            ids.append(q.lastrowid)
        q.execute("INSERT INTO arsip_siup(user_id,petugas,uraian_informasi,alamat,tahun,nomor_boks,nomor_berkas) VALUES(%s,'Petugas Test','PT UI REPORT','Jl. Test','2015',%s,1)",(ids[0],'box_'+key));c.commit()
    other_session=ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None).start_session(ids[1],'inactive_'+key,'2015')
    with db.get_connection() as c,c.cursor() as q:
        q.execute('UPDATE users SET is_active=0 WHERE id=%s',(ids[1],));c.commit()
    token=auth.create_user_session(ids[0])
    try:
        with patch('modules.google_form_handler.officer_choices', return_value=('Petugas Uji',)):
            yield ids[0],token,other_session
    finally:
        with db.get_connection() as c,c.cursor() as q:
            q.execute('DELETE FROM peminjaman_arsip WHERE arsip_id IN (SELECT id FROM arsip_siup WHERE user_id IN (%s,%s))',tuple(ids))
            for table in ('audit_logs','arsip_siup','user_sessions'):
                q.execute(f'DELETE FROM `{table}` WHERE user_id IN (%s,%s)',tuple(ids))
            q.execute('DELETE FROM archive_sessions WHERE assigned_user_id IN (%s,%s)',tuple(ids));q.execute('DELETE FROM users WHERE id IN (%s,%s)',tuple(ids));c.commit()


@pytest.mark.parametrize('section',['Pengguna dan Mapping','Sesi Boks','Status AI dan Sistem','Audit Log','Backup dan Restore','Layanan Arsip'])
def test_admin_sections_and_inactive_assignments_render(admin_fixture,section):
    from streamlit.testing.v1 import AppTest
    _,token,_=admin_fixture
    with patch('modules.google_form_handler.officer_choices',return_value=('Petugas Uji',)):
        app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py'),default_timeout=20)
        app.session_state['session_token']=token;app.session_state['navigation']='Pengaturan';app.run()
        assert not app.exception
        next(w for w in app.selectbox if w.label=='Menu Administrator').set_value(section).run()
        assert not app.exception
        if section=='Sesi Boks':
            assert any(w.label=='Sesi Boks' for w in app.selectbox)
        if section=='Layanan Arsip':
            next(w for w in app.radio if w.label=='Layanan Arsip').set_value('Laporan PDF').run()
            assert not app.exception
            next(w for w in app.button if w.label=='Buat Label Boks PDF').click().run()
            assert not app.exception


def test_history_default_excludes_legacy_and_all_filter_exports(admin_fixture):
    from streamlit.testing.v1 import AppTest
    _,token,_=admin_fixture
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py'),default_timeout=20)
    app.session_state['session_token']=token;app.session_state['navigation']='Riwayat Arsip';app.run()
    assert not app.exception
    next(w for w in app.selectbox if w.label=='Status Arsip').set_value('Semua (termasuk draft)').run()
    assert not app.exception
    assert any('PT UI REPORT' in frame.value['JENIS ARSIP / URAIAN INFORMASI'].values for frame in app.dataframe)


@pytest.fixture(autouse=True)
def expose_unexpected_ui_errors(monkeypatch):
    def raise_error(exc):
        raise exc
    monkeypatch.setattr('views.common.show_error',raise_error)


def test_session_start_defaults_pause_resume_and_empty_finalization_guard_ui(admin_fixture):
    from streamlit.testing.v1 import AppTest
    uid,token,_=admin_fixture
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py'),default_timeout=20)
    app.session_state['session_token']=token;app.run()
    next(w for w in app.text_input if w.label=='Nomor Boks').set_value(str(int(uuid.uuid4().hex[:8],16)))
    next(w for w in app.text_input if w.label=='Tahun Default').set_value('2015')
    next(w for w in app.number_input if w.label.startswith('Estimasi Hardfile')).set_value(75)
    next(w for w in app.button if w.label=='Mulai Sesi Boks').click().run()
    assert not app.exception
    service=ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None);session=service.sessions(uid)[0]
    assert session['default_year']=='2015'
    app.radio(key='navigation').set_value('Scan Arsip').run()
    next(w for w in app.text_input if w.label.startswith('Ubah Tahun Default')).set_value('2016')
    next(w for w in app.button if w.label=='Simpan Default Sesi').click().run()
    assert service.session(session['id'],uid)['default_year']=='2016'
    next(w for w in app.button if w.label=='Jeda Pengerjaan').click().run()
    assert service.session(session['id'],uid)['status']=='PAUSED'
    next(w for w in app.button if w.label=='Lanjutkan Sesi').click().run()
    assert service.session(session['id'],uid)['status']=='ACTIVE'
    assert next(w for w in app.button if w.label=='Finalisasi Data Boks').disabled
    assert service.session(session['id'],uid)['submission_mode']=='BOX_BATCH'
    assert service.session(session['id'],uid)['workflow_stage']=='COLLECTING'
    assert all(w.label!='Selesaikan Boks' for w in app.button)
    assert not app.exception


def test_explicit_upload_groups_three_images_as_two_hardfiles(admin_fixture,tmp_path):
    import io
    from PIL import Image
    from views.scanner import _add_groups
    from modules.storage_manager import save_draft_documents
    uid,_,_=admin_fixture
    service=ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None);session=service.start_session(uid,'group_'+uuid.uuid4().hex[:8],'2015')
    buf=io.BytesIO();Image.new('RGB',(64,80),'white').save(buf,format='PNG')
    docs=[(f'page{i}.png',buf.getvalue()) for i in range(3)]
    def local_save(sid,did,documents):return save_draft_documents(sid,did,documents,root=tmp_path)
    state={}
    with patch('views.scanner.st.session_state',state),patch('views.scanner.flash'),patch('modules.storage_manager.save_draft_documents',side_effect=local_save):
        _add_groups(service,{'id':uid},session,docs,[1,1,2])
    rows=service.records(session['id'],uid)
    assert len(rows)==2 and all(r['jumlah']==1 and r['nomor_berkas'] is None for r in rows)
    import json
    assert len(json.loads((Path(rows[0]['folder_arsip'])/'metadata.json').read_text())['documents'])==2
    assert service.session(session['id'],uid)['next_file_number']==1
