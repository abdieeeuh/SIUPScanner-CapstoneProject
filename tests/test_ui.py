"""UI regressions tested with synthetic records; no external form submission."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch


class WorkflowPresentationTests(unittest.TestCase):
    def test_progress_uses_confirmations_and_never_caps_box(self):
        from views.common import session_progress
        session = {"estimated_document_count": 75}
        rows = [{"google_form_status": "SUBMISSION_CONFIRMED"}] * 80
        rows += [{"google_form_status": "VERIFIED"}] * 3
        result = session_progress(session, rows)
        self.assertEqual(result["confirmed"], 80)
        self.assertEqual(result["pending"], 3)
        self.assertTrue(result["over_estimate"])
        self.assertEqual(result["progress"], 1.0)
        self.assertEqual(result["remaining"], 0)

    def test_no_estimate_has_no_percentage(self):
        from views.common import session_progress
        self.assertIsNone(session_progress({}, []) ["progress"])

    def test_next_document_clears_previous_company_and_upload_state(self):
        from views.common import advance_document
        state = {"record:1:company": "PT LAMA", "record:1:address": "Jl. Lama",
                 "selected_record": 1, "upload_generation": 0, "pending_upload": b"old",
                 "auth_user": {"id": 2}, "active_session_id": 99}
        rows = [{"id": 1, "google_form_status": "SUBMISSION_CONFIRMED"},
                {"id": 2, "google_form_status": "DRAFT"}]
        advance_document(state, rows)
        self.assertEqual(state["selected_record"], 2)
        self.assertNotIn("record:1:company", state)
        self.assertNotIn("pending_upload", state)
        self.assertEqual(state["upload_generation"], 1)
        self.assertEqual(state["active_session_id"], 99)

    def test_current_document_does_not_inherit_previous_widget(self):
        from views.common import initialize_record_widgets
        state = {"record:1:company": "PT LAMA"}
        initialize_record_widgets(state, {"id": 2, "uraian_informasi": "PT BARU",
                                        "alamat": "Jl. Baru", "tahun": "2015",
                                        "tingkat_perkembangan": "BAIK"})
        self.assertEqual(state["record:2:company"], "PT BARU")
        state["record:2:company"] = "PT KOREKSI"
        initialize_record_widgets(state, {"id": 2, "uraian_informasi": "PT BARU"})
        self.assertEqual(state["record:2:company"], "PT KOREKSI")

    def test_export_pending_includes_explicit_status(self):
        from views.history import export_frame
        rows = [{"petugas": "Petugas A", "uraian_informasi": "PT BARU", "alamat": "Jl. X",
                 "tahun": "2015", "tingkat_perkembangan": "BAIK", "jumlah": 1,
                 "nomor_boks": "00125", "nomor_berkas": None, "folder_arsip": "local",
                 "google_form_status": "VERIFIED", "provisional_file_number": 3}]
        frame = export_frame(rows)
        self.assertIn("STATUS GOOGLE FORM", frame.columns)
        self.assertEqual(frame.iloc[0]["NOMOR BERKAS"], "")
        self.assertEqual(frame.iloc[0]["NOMOR BOKS"], "00125")


class StreamlitSmokeTests(unittest.TestCase):
    def test_login_renders_without_database_or_model(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run(timeout=10)
        self.assertEqual(list(app.exception), [])
        self.assertTrue(any(field.label == "Username" for field in app.text_input))
        self.assertFalse(any(button.label == "Buat Akun Baru" for button in app.button))

    def test_expired_session_reaches_login_and_clears_document(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
        app.session_state["session_token"] = "expired"
        app.session_state["auth_user"] = {"id": 1, "full_name": "Petugas A"}
        app.session_state["record:1:company"] = "PRIVATE"
        with patch("modules.auth_manager.validate_session_token", return_value=None):
            app.run(timeout=10)
        self.assertEqual(list(app.exception), [])
        self.assertTrue(any(field.label == "Username" for field in app.text_input))
        self.assertNotIn("record:1:company", app.session_state)


if __name__ == "__main__":
    unittest.main()


def test_discarded_is_not_pending_or_next():
    from views.common import advance_document, session_progress
    rows=[{'id':1,'google_form_status':'DISCARDED'}, {'id':2,'google_form_status':'SUBMISSION_CONFIRMED'}]
    assert session_progress({},rows)['pending']==0
    state={}
    advance_document(state,rows)
    assert state['selected_record'] is None
