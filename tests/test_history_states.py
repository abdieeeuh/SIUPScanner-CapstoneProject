"""History distinguishes box numbering finality, pending receipts and reconciliation."""

from copy import deepcopy
from contextlib import contextmanager
from datetime import date, datetime
from unittest.mock import Mock, patch

import pytest
from streamlit.testing.v1 import AppTest

from views.history import CONFIRMED, export_frame, history_rows


OFFICER = {"id": 7, "role": "petugas"}
SOURCE = "from unittest.mock import Mock\nfrom views.history import render_history\nrender_history(Mock(), {'id':7,'role':'petugas'})"


def record(identifier=1, **changes):
    return {
        "id": identifier,
        "draft_id": f"synthetic-draft-{identifier}",
        "user_id": 7,
        "petugas": "Petugas Uji",
        "nomor_boks": "00427",
        "nomor_berkas": identifier,
        "uraian_informasi": f"PT CONTOH {identifier}",
        "alamat": "Jalan Contoh Nomor 3",
        "tahun": "2015",
        "tingkat_perkembangan": "BAIK",
        "jumlah": 1,
        "folder_arsip": "storage_arsip/final",
        "google_form_status": CONFIRMED,
        "verification_status": "TERVERIFIKASI",
        "created_at": datetime(2026, 11, 15, 10, 30),
        "original_ai_output": '{"nama_perusahaan":"PT CONTOH","alamat":"Jalan Contoh"}',
        **changes,
    }


def widget(app, kind, label):
    return next(item for item in getattr(app, kind) if item.label == label)


def companies(app):
    assert not app.exception
    return list(app.dataframe[0].value["JENIS ARSIP / URAIAN INFORMASI"])


@contextmanager
def mocked_history(rows):
    """UI fixture emulates repository responses; SQL authorization has separate tests."""
    def query(user_id, filters, **pagination):
        selected = []
        for row in rows:
            if any(filters.get(key) and str(row.get(key)) != filters[key] for key in ('nomor_boks', 'petugas', 'tahun')):
                continue
            scope, status = filters['scope'], row['google_form_status']
            if scope == 'Terkonfirmasi' and (status != CONFIRMED or not row['nomor_berkas']):
                continue
            if scope == 'Terverifikasi' and row['verification_status'] != 'TERVERIFIKASI':
                continue
            if scope == 'Data lama' and status != 'LEGACY_UNRECONCILED':
                continue
            if scope == 'Menunggu Google Form' and status not in {'BATCH_READY', 'AUTO_UNCERTAIN', 'AUTO_SUBMITTING'}:
                continue
            if filters.get('keyword') and filters['keyword'].casefold() not in f"{row['uraian_informasi']} {row['alamat']}".casefold():
                continue
            if filters.get('start'):
                try:
                    day = date.fromisoformat(str(row['created_at'])[:10])
                    if not filters['start'] <= day <= filters['end']:
                        continue
                except ValueError:
                    continue
            selected.append(row)
        return {'records': selected, 'total': len(selected)}
    with patch('views.history.query_archive_history', side_effect=query), \
         patch('views.history.get_history_detail', side_effect=lambda uid, rid: next(row for row in rows if row['id'] == rid)), \
         patch('views.history.export_history_records', return_value=iter(rows)):
        yield


def test_officer_history_uses_authorized_sql_page():
    rows = [record()]
    with patch("views.history.query_archive_history", return_value={"records": rows}) as fetch:
        assert history_rows(OFFICER) == rows
        fetch.assert_called_once_with(7, {"scope": "Semua (termasuk draft)"})


def test_partial_box_receipt_export_is_labelled_until_official_number_finalizes():
    frame = export_frame([record(), record(2, nomor_berkas=None)])
    assert frame.iloc[1]["NOMOR BERKAS"] == ""
    assert frame.iloc[1]["STATUS GOOGLE FORM"] == "Form terkonfirmasi; menunggu finalisasi nomor boks"
    assert "STATUS GOOGLE FORM" not in export_frame([record()]).columns
    assert len(export_frame([]).columns) == 9


def test_empty_history_has_no_download_or_record_controls():
    with mocked_history([]):
        app = AppTest.from_string(SOURCE).run()
        assert app.info and not app.dataframe and not app.exception


def test_confirmed_history_excludes_partial_batch_receipts_and_pending_records():
    rows = [
        record(),
        record(2, nomor_berkas=None),
        record(3, google_form_status="BATCH_READY", nomor_berkas=None),
    ]
    with mocked_history(rows):
        app = AppTest.from_string(SOURCE).run()
        assert companies(app) == ["PT CONTOH 1"]
        widget(app, "selectbox", "Status Arsip").set_value("Semua (termasuk draft)").run()
        assert companies(app) == ["PT CONTOH 1", "PT CONTOH 2", "PT CONTOH 3"]
        widget(app, "selectbox", "Status Arsip").set_value("Menunggu Google Form").run()
        assert companies(app) == ["PT CONTOH 3"]


@pytest.mark.parametrize(
    "scope,expected", [("Terverifikasi", ["PT CONTOH 1", "PT CONTOH 3"]), ("Data lama", ["PT CONTOH 3"])]
)
def test_history_verification_and_legacy_filters_are_independent(scope, expected):
    rows = [
        record(),
        record(2, google_form_status="DRAFT", verification_status="PERLU_DIPERIKSA"),
        record(3, google_form_status="LEGACY_UNRECONCILED"),
    ]
    with mocked_history(rows):
        app = AppTest.from_string(SOURCE).run()
        widget(app, "selectbox", "Status Arsip").set_value(scope).run()
        assert companies(app) == expected


@pytest.mark.parametrize(
    "field,choice", [("Nomor Boks", "00427"), ("Petugas", "Petugas Uji"), ("Tahun Dokumen", "2015")]
)
def test_metadata_filters_retain_exact_box_identity_and_matching_account(field, choice):
    rows = [record(), record(2, nomor_boks="427", petugas="Petugas Lain", tahun="2016")]
    with mocked_history(rows):
        app = AppTest.from_string(SOURCE).run()
        widget(app, "text_input", field).set_value(choice).run()
        assert companies(app) == ["PT CONTOH 1"]


def test_date_filter_handles_old_string_datetime_missing_and_corrupt_timestamps():
    rows = [
        record(),
        record(2, created_at="2026-11-15T10:45:00"),
        record(3, created_at="2026-11-14"),
        record(4, created_at="not a date"),
        record(5, created_at=None),
    ]
    with mocked_history(rows):
        app = AppTest.from_string(SOURCE).run()
        widget(app, "checkbox", "Filter Tanggal Pengerjaan").check().run()
        widget(app, "date_input", "Rentang Tanggal").set_value((date(2026, 11, 15), date(2026, 11, 15))).run()
        assert companies(app) == ["PT CONTOH 1", "PT CONTOH 2"]
        widget(app, "text_input", "Cari Nama Perusahaan atau Alamat").set_value("tidak ditemukan").run()
        assert not app.dataframe
        assert not any(item.label == "Lihat Detail Hardfile" for item in app.selectbox)


def test_export_failure_preserves_records_and_keeps_historical_detail_available():
    rows = [record(original_ai_output="invalid JSON")]
    before = deepcopy(rows)
    with (
        mocked_history(rows),
        patch(
            "modules.excel_handler.dataframe_to_excel_bytes",
            side_effect=RuntimeError("Sensitive database path"),
        ),
    ):
        app = AppTest.from_string(SOURCE).run()
        widget(app, "button", "Siapkan Rekap Seluruh Hasil Filter").click().run()
        assert companies(app) == ["PT CONTOH 1"]
        assert any("Data MySQL tetap tersimpan" in warning.value for warning in app.warning)
        assert all("Sensitive" not in error.value for error in app.error)
        assert any("Tidak tersedia untuk record" in caption.value for caption in app.caption)
        assert rows == before


@pytest.mark.parametrize("failure", [False, True])
def test_finalized_record_can_recover_original_storage_without_resubmitting(failure):
    rows = [record(folder_arsip="storage_arsip/drafts/synthetic-id")]
    with (
        mocked_history(rows),
        patch("views.scanner.recover_storage") as recover,
    ):
        if failure:
            recover.side_effect = ValueError("Original belum dapat ditemukan.")
        app = AppTest.from_string(SOURCE).run()
        assert any("folder original" in warning.value for warning in app.warning)
        widget(app, "button", "Periksa / Pulihkan Lokasi Dokumen").click().run()
        assert recover.call_args.args[1:] == (OFFICER, rows[0])
        assert not app.exception
        if failure:
            assert app.error[0].value == "Original belum dapat ditemukan."
        else:
            assert any("tersinkronisasi" in success.value for success in app.success)


@pytest.mark.parametrize(
    "outcome,state", [("Sudah terkirim", "CONFIRMED"), ("Dipastikan belum terkirim", "NOT_SENT")]
)
@pytest.mark.parametrize("failure", [False, True])
def test_uncertain_submission_requires_explicit_accountable_reconciliation(outcome, state, failure):
    rows = [record(google_form_status="AUTO_UNCERTAIN", nomor_berkas=None, archive_session_id=12)]
    dispatcher = Mock()
    dispatcher.latest.return_value = {"status": "UNCERTAIN"}
    if failure:
        dispatcher.reconcile.side_effect = ValueError("Sesi boks sedang terkunci.")
    with (
        mocked_history(rows),
        patch("modules.form_dispatch.FormDispatch", return_value=dispatcher),
    ):
        app = AppTest.from_string(SOURCE).run()
        widget(app, "selectbox", "Status Arsip").set_value("Menunggu Google Form").run()
        assert widget(app, "button", "Simpan Rekonsiliasi").disabled
        widget(app, "selectbox", "Hasil Pemeriksaan").set_value(outcome)
        widget(app, "text_input", "Dasar Rekonsiliasi").set_value("Telah diperiksa pada rekap resmi")
        widget(
            app, "checkbox", "Saya telah memeriksa status pengiriman dan bertanggung jawab atas hasilnya"
        ).check().run()
        dispatcher.reconcile.assert_not_called()
        widget(app, "button", "Simpan Rekonsiliasi").click().run()
        dispatcher.reconcile.assert_called_once_with(1, 7, state, "Telah diperiksa pada rekap resmi")
        assert not app.exception
        if failure:
            assert app.error[0].value == "Sesi boks sedang terkunci."


@pytest.mark.parametrize("job", [None, {"status": "QUEUED"}])
def test_submission_without_completed_worker_attempt_cannot_be_marked_or_retried(job):
    rows = [record(google_form_status="AUTO_SUBMITTING", nomor_berkas=None, archive_session_id=12)]
    dispatcher = Mock()
    dispatcher.latest.return_value = job
    with (
        mocked_history(rows),
        patch("modules.form_dispatch.FormDispatch", return_value=dispatcher),
    ):
        app = AppTest.from_string(SOURCE).run()
        widget(app, "selectbox", "Status Arsip").set_value("Menunggu Google Form").run()
        assert any("Jangan kirim ulang" in info.value for info in app.info)
        assert not any(item.label == "Simpan Rekonsiliasi" for item in app.button)
        dispatcher.reconcile.assert_not_called()
