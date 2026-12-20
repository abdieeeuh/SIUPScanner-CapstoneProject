"""Critical Streamlit flow + real disposable MySQL; no form is requested/submitted."""

import io
import os
import secrets
from pathlib import Path
import uuid
from unittest.mock import patch
import pytest
from PIL import Image

pytestmark = pytest.mark.skipif(os.getenv("ARSIP_MYSQL_TEST") != "1", reason="Dedicated local DB disabled")


@pytest.mark.parametrize("automatic", [False, True])
def test_verification_confirmation_and_next_document(tmp_path, automatic):
    from streamlit.testing.v1 import AppTest
    from modules import auth_manager as auth, db_manager as db
    from modules.archive_session_manager import ArchiveService
    from modules.storage_manager import save_draft_documents

    assert db.MYSQL_DATABASE.endswith("_test") and db.MYSQL_PORT != 3306
    username = "ui_" + uuid.uuid4().hex[:12]
    password = secrets.token_urlsafe(24)
    service = ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None)
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users(username,full_name,password_hash,google_form_officer) VALUES(%s,%s,%s,%s)",
            (username, "Petugas Uji", auth._hash_password(password), "Petugas Uji"),
        )
        uid = cur.lastrowid
        conn.commit()
    session = service.start_session(uid, str(int(uuid.uuid4().hex[:8], 16)), "2015", 75, "BAIK")
    # Existing per-record sessions retain their recovery path; new sessions use box batches.
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE archive_sessions SET submission_mode='PER_RECORD' WHERE id=%s", (session["id"],))
        conn.commit()
    session = service.session(session["id"], uid)
    image = Image.new("RGB", (160, 200), "white")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    did = str(uuid.uuid4())
    info = save_draft_documents(session["id"], did, [("scan.png", buf.getvalue())], root=tmp_path)
    record = service.create_draft(session["id"], uid, did, info["folder"], info["document_hash"])

    def button(app, label):
        return next(w for w in app.button if w.label == label)

    def check(app, label):
        return next(w for w in app.checkbox if w.label == label)

    try:
        with (
            patch("modules.google_form_handler.officer_choices", return_value=("Petugas Uji",)),
            patch("modules.storage_manager.STORAGE_ROOT", tmp_path),
            patch(
                "modules.form_dispatch.configured_transport", return_value="browser" if automatic else None
            ),
        ):
            app = AppTest.from_file(
                str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=20
            ).run()
            next(w for w in app.text_input if w.label == "Username").set_value(username)
            next(w for w in app.text_input if w.label == "Password").set_value(password)
            button(app, "Masuk").click().run()
            assert not app.exception
            app.radio(key="navigation").set_value("Scan Arsip").run()
            assert not app.exception
            app.text_input(key=f"record:{record['id']}:company").set_value("PT MAJU BERSAMA").run()
            app.text_area(key=f"record:{record['id']}:address").set_value(
                "Jl. Raya Darmo No. 25, Surabaya"
            ).run()
            app.text_input(key=f"record:{record['id']}:year").set_value("2016").run()
            saved = service.records(session["id"], uid)[0]
            assert saved["tahun"] == "2016" and saved["uraian_informasi"] == "PT MAJU BERSAMA"
            assert service.session(session["id"], uid)["default_year"] == "2015"
            check(
                app, "Saya telah memeriksa data dengan dokumen asli, termasuk tahun dan kondisi fisik"
            ).check().run()
            if automatic:
                from types import SimpleNamespace
                from unittest.mock import Mock
                from modules.form_dispatch import FormDispatch
                from modules.automatic_submission import canonical_payload

                client = Mock()
                client.submit.side_effect = lambda row, key: SimpleNamespace(
                    status="SUBMITTED",
                    idempotency_key=key,
                    payload_hash=canonical_payload(row)[1],
                    remote_response_id=None,
                    attempted=True,
                )
                button(app, "Verifikasi dan Kirim Google Form").click().run()
                queued = service.records(session["id"], uid)[0]
                assert queued["google_form_status"] == "AUTO_QUEUED"
                assert service.session(session["id"], uid)["next_file_number"] == 1
                client.submit.assert_not_called()
                FormDispatch(service, client_factory=lambda _: client).run_once()
                assert client.submit.call_count == 1
                app.run()
            else:
                button(app, "Verifikasi Data").click().run()
                button(app, "Siapkan Google Form").click().run()
                assert service.session(session["id"], uid)["next_file_number"] == 1
                button(app, "Buka Google Form").click().run()
                assert service.session(session["id"], uid)["next_file_number"] == 1
                check(
                    app, "Saya telah menekan Kirim dan melihat konfirmasi berhasil pada Google Form"
                ).check().run()
                assert not button(app, "Konfirmasi Berhasil Diinput").disabled
                button(app, "Konfirmasi Berhasil Diinput").click().run()
            assert not app.exception
            saved = service.records(session["id"], uid)[0]
            assert saved["google_form_status"] == "SUBMISSION_CONFIRMED"
            assert (
                saved["confirmation_method"] == ("BROWSER_CONFIRMED" if automatic else "OFFICER_CONFIRMED")
                and saved["nomor_berkas"] == 1
            )
            assert saved["remote_response_id"] is None
            assert service.session(session["id"], uid)["next_file_number"] == 2
            assert f"record:{record['id']}:company" not in app.session_state
            app.run()
            assert service.session(session["id"], uid)["next_file_number"] == 2
    finally:
        with db.get_connection() as conn, conn.cursor() as cur:
            for table in ("audit_logs", "user_sessions", "arsip_siup"):
                cur.execute(f"DELETE FROM `{table}` WHERE user_id=%s", (uid,))
            cur.execute("DELETE FROM archive_sessions WHERE assigned_user_id=%s", (uid,))
            cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_batch_validates_two_hardfiles_before_any_form_and_closes_after_recap(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from streamlit.testing.v1 import AppTest
    from modules import auth_manager as auth, db_manager as db
    from modules.archive_session_manager import ArchiveService
    from modules.storage_manager import save_draft_documents
    from modules.form_dispatch import FormDispatch
    from modules.automatic_submission import canonical_payload

    assert db.MYSQL_DATABASE.endswith("_test") and db.MYSQL_PORT != 3306
    username = "batch_ui_" + uuid.uuid4().hex[:12]
    password = secrets.token_urlsafe(24)
    service = ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None)
    with db.get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users(username,full_name,password_hash,google_form_officer) VALUES(%s,%s,%s,%s)",
            (username, "Petugas Uji", auth._hash_password(password), "Petugas Uji"),
        )
        uid = cur.lastrowid
        conn.commit()
    session = service.start_session(uid, str(int(uuid.uuid4().hex[:8], 16)), "2015", 75, "BAIK")
    image = Image.new("RGB", (160, 200), "white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    records = []
    for _ in range(2):
        identifier = str(uuid.uuid4())
        info = save_draft_documents(
            session["id"], identifier, [("scan.png", buffer.getvalue())], root=tmp_path
        )
        records.append(
            service.create_draft(session["id"], uid, identifier, info["folder"], info["document_hash"])
        )

    def button(app, label):
        return next(widget for widget in app.button if widget.label == label)

    def check(app, label):
        return next(widget for widget in app.checkbox if widget.label == label)

    try:
        with (
            patch("modules.google_form_handler.officer_choices", return_value=("Petugas Uji",)),
            patch("modules.storage_manager.STORAGE_ROOT", tmp_path),
            patch("modules.form_dispatch.configured_transport", return_value="browser"),
        ):
            app = AppTest.from_file(
                str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=20
            ).run()
            next(widget for widget in app.text_input if widget.label == "Username").set_value(username)
            next(widget for widget in app.text_input if widget.label == "Password").set_value(password)
            button(app, "Masuk").click().run()
            app.radio(key="navigation").set_value("Scan Arsip").run()
            first, second = records
            assert not any(widget.label == "Metode Pembacaan" for widget in app.selectbox)
            assert any(widget.label == "Proses Ulang" for widget in app.button)
            for index, record in enumerate(records):
                prefix = f"record:{record['id']}:"
                # This fixture intentionally reuses identical image bytes for two hardfiles.
                app.text_input(key=f"duplicate_reason:{record['id']}").set_value('Fixture dua hardfile fisik berbeda').run()
                button(app, 'Simpan Alasan Pengecualian Duplikat').click().run()
                assert app.text_input(key=prefix + "year").value == "2015"
                app.text_input(key=prefix + "company").set_value(f"PT UJI BATCH {index + 1}").run()
                app.text_area(key=prefix + "address").set_value("Jl. Uji Batch No. 1").run()
                if index == 0:
                    app.text_input(key=prefix + "year").set_value("2016").run()
                check(
                    app, "Saya telah memeriksa data dengan dokumen asli, termasuk tahun dan kondisi fisik"
                ).check().run()
                button(app, "Simpan Validasi dan Lanjut Hardfile").click().run()
                assert not app.exception
                assert prefix + "company" not in app.session_state
                with db.get_connection() as conn, conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) AS n FROM form_submission_jobs WHERE user_id=%s", (uid,))
                    assert cur.fetchone()["n"] == 0
                assert service.session(session["id"], uid)["next_file_number"] == 1
            assert len(app.get("file_uploader")) == 1
            assert not any(widget.label == "Kirim Boks ke Google Form" for widget in app.button)
            saved = service.records(session["id"], uid)
            assert [row["tahun"] for row in saved] == ["2016", "2015"]
            assert all(
                row["google_form_status"] == "VERIFIED" and row["nomor_berkas"] is None for row in saved
            )
            check(app, "Seluruh hardfile fisik sudah didata").check().run()
            button(app, "Finalisasi Data Boks").click().run()
            assert not app.exception
            assert service.session(session["id"], uid)["workflow_stage"] == "FINALIZED"
            assert len(app.get("file_uploader")) == 0
            assert not any(widget.label == "Nama Perusahaan" for widget in app.text_input)
            assert [row["provisional_file_number"] for row in service.records(session["id"], uid)] == [1, 2]
            button(app, "Kirim Boks ke Google Form").click().run()
            assert not app.exception
            client = Mock()
            client.submit.side_effect = lambda row, key: SimpleNamespace(
                status="SUBMITTED",
                idempotency_key=key,
                payload_hash=canonical_payload(row)[1],
                remote_response_id=None,
                attempted=True,
            )
            dispatcher = FormDispatch(service, client_factory=lambda _: client, transport="browser")
            dispatcher.run_once()
            assert client.submit.call_count == 1
            assert service.session(session["id"], uid)["next_file_number"] == 1
            assert all(row["nomor_berkas"] is None for row in service.records(session["id"], uid))
            dispatcher.run_once()
            assert client.submit.call_count == 2
            assert [row["nomor_berkas"] for row in service.records(session["id"], uid)] == [1, 2]
            dispatcher.run_once()
            app.run()
            assert not app.exception
            assert service.session(session["id"], uid)["workflow_stage"] == "READY_TO_CLOSE"
            button(app, "Tutup Sesi Boks").click().run()
            assert not app.exception
            assert service.session(session["id"], uid)["status"] == "COMPLETED"
            assert service.session(session["id"], uid)["next_file_number"] == 3
            assert client.submit.call_count == 2
    finally:
        with db.get_connection() as conn, conn.cursor() as cur:
            for table in ("audit_logs", "user_sessions", "arsip_siup"):
                cur.execute(f"DELETE FROM `{table}` WHERE user_id=%s", (uid,))
            cur.execute("DELETE FROM archive_sessions WHERE assigned_user_id=%s", (uid,))
            cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()
