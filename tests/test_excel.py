import io
import pandas as pd
from openpyxl import load_workbook
from modules.excel_handler import COLUMNS, dataframe_to_excel_bytes, append_to_excel


def test_export_keeps_nine_columns_and_escapes_formula():
    frame = pd.DataFrame([{'PETUGAS':'=1+1','ALAMAT':' \t@SUM(A1)','NOMOR BERKAS':1}])
    raw = dataframe_to_excel_bytes(frame)
    ws = load_workbook(io.BytesIO(raw)).active
    assert [cell.value for cell in ws[1]] == COLUMNS
    assert ws['A2'].data_type == 's'
    assert ws['A2'].value.startswith("'")
    assert frame.iloc[0]['PETUGAS'] == '=1+1'


def test_append_escapes_formula(tmp_path):
    path = tmp_path/'test.xlsx'
    append_to_excel({'PETUGAS':'=1+1'},path)
    append_to_excel({'PETUGAS':'+cmd'},path)
    ws = load_workbook(path).active
    assert ws['A2'].data_type == 's' and ws['A3'].data_type == 's'
    assert ws['A3'].value.startswith("'")


def test_pending_export_explicit_status():
    frame = pd.DataFrame([{'PETUGAS':'A','STATUS GOOGLE FORM':'VERIFIED'}])
    raw = dataframe_to_excel_bytes(frame)
    ws = load_workbook(io.BytesIO(raw)).active
    assert ws.cell(1,10).value == 'STATUS GOOGLE FORM'


def test_existing_export_escapes_formulas(tmp_path):
    from openpyxl import Workbook
    from modules.excel_handler import get_excel_bytes
    path=tmp_path/'legacy.xlsx'
    wb=Workbook()
    wb.active.append(['PETUGAS'])
    wb.active.append(['=1+1'])
    wb.save(path)
    raw=get_excel_bytes(path)
    assert load_workbook(io.BytesIO(raw)).active['A2'].data_type == 's'


def test_legacy_recap_read_count_sequence_duplicate_and_rebuild(tmp_path):
    from modules.excel_handler import get_record_count,get_records_df,get_next_berkas_number,check_duplicate_record,rebuild_excel_from_records,get_excel_bytes
    path=tmp_path/'recap.xlsx'
    assert get_record_count(path)==0 and get_records_df(path).empty and get_next_berkas_number(path)==1
    assert get_excel_bytes(path) is None
    assert not check_duplicate_record(path,'PT A','2015')
    rebuild_excel_from_records([{'petugas':'A','uraian_informasi':'PT A','nomor_boks':'001','nomor_berkas':10,'tahun':'2015','alamat':'Jalan A'}],path)
    assert get_record_count(path)==1
    assert get_next_berkas_number(path)==11
    assert check_duplicate_record(path,' pt a ','2015')
    assert not check_duplicate_record(path,'','2015')
    path.write_bytes(b'corrupt')
    assert get_record_count(path)==0 and get_records_df(path).empty


def test_eval_csv_append(tmp_path):
    from modules.excel_handler import append_eval_log
    path=tmp_path/'evaluation.csv'
    append_eval_log({'officer':'=1+1','seconds':3.2},path)
    append_eval_log({'officer':'A','seconds':2},path)
    frame=pd.read_csv(path)
    assert len(frame)==2 and frame.iloc[0]['officer'].startswith("'")


def test_legacy_narrow_workbook_adds_new_columns(tmp_path):
    from openpyxl import Workbook
    path=tmp_path/'old.xlsx'
    wb=Workbook()
    wb.active.append(COLUMNS[:8])
    wb.save(path)
    append_to_excel({'PETUGAS':'A','NOMOR BERKAS':2},path)
    ws=load_workbook(path).active
    assert ws.cell(1,9).value=='FOLDER_ARSIP'


def test_recap_preserves_box_leading_zero(tmp_path):
    from modules.excel_handler import get_records_df
    path=tmp_path/'recap.xlsx'
    append_to_excel({'NOMOR BOKS':'00125','TAHUN':'2015'},path)
    assert get_records_df(path).iloc[0]['NOMOR BOKS']=='00125'


def test_default_rebuild_excludes_pending(tmp_path):
    from modules.excel_handler import rebuild_excel_from_records,get_record_count
    path=tmp_path/'recap.xlsx'
    records=[{'google_form_status':'SUBMISSION_CONFIRMED','nomor_berkas':1}, {'google_form_status':'VERIFIED','provisional_file_number':2}]
    rebuild_excel_from_records(records,path)
    assert get_record_count(path)==1
    rebuild_excel_from_records(records,path,include_pending=True)
    ws=load_workbook(path).active
    assert ws.cell(1,10).value=='STATUS GOOGLE FORM'
    assert ws.cell(3,10).value=='VERIFIED'


def test_final_recap_excludes_remote_confirmed_without_official_number(tmp_path):
    from modules.excel_handler import rebuild_excel_from_records
    rows=[{'petugas':'Test','uraian_informasi':'PT WAIT','google_form_status':'SUBMISSION_CONFIRMED','nomor_berkas':None},
          {'petugas':'Test','uraian_informasi':'PT FINAL','google_form_status':'SUBMISSION_CONFIRMED','nomor_berkas':1}]
    path=tmp_path/'final.xlsx';rebuild_excel_from_records(rows,path)
    ws=load_workbook(path).active
    assert ws.max_row==2 and ws['B2'].value=='PT FINAL'
    rebuild_excel_from_records(rows,path,include_pending=True)
    assert load_workbook(path).active.max_row==3
