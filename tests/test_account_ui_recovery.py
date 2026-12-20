"""Account UI actions against synthetic identity/services; no SQL or Form calls."""

from unittest.mock import Mock, patch
import pytest
from streamlit.testing.v1 import AppTest

USER = {
    "id": 7,
    "username": "operator.test",
    "full_name": "Petugas Uji",
    "role": "petugas",
    "totp_enabled": False,
}
ADMIN = {**USER, "role": "admin"}
USERS = [
    {
        "id": 8,
        "username": "other.test",
        "full_name": "Petugas Lain",
        "role": "petugas",
        "totp_enabled": False,
        "is_active": True,
        "active_sessions": 2,
        "google_form_officer": "Pilihan Uji",
    }
]


def _png():
    import io
    from PIL import Image

    data = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(data, format="PNG")
    return data.getvalue()


def item(app, kind, label):
    return next(widget for widget in getattr(app, kind) if widget.label == label)


def script(function, user=USER):
    return f"from views.settings import {function}\n{function}({user!r})"


@pytest.mark.parametrize("success", [False, True])
def test_password_change_uses_entered_values_and_logs_out_only_on_success(success):
    with (
        patch(
            "views.settings.auth.change_user_password", return_value=(success, "Periksa password.")
        ) as change,
        patch("views.settings.logout") as logout,
    ):
        app = AppTest.from_string(script("password_form")).run()
        for label, value in [
            ("Password Saat Ini", "Current private secret!"),
            ("Password Baru", "New private secret!"),
            ("Konfirmasi Password Baru", "New private secret!"),
        ]:
            item(app, "text_input", label).set_value(value)
        item(app, "button", "Perbarui Password").click().run()
        change.assert_called_once_with(
            7, "Current private secret!", "New private secret!", "New private secret!"
        )
        assert logout.called is success and not app.exception
        if not success:
            assert app.error[0].value == "Periksa password."


def test_totp_setup_never_enables_without_explicit_code_then_clears_private_secret():
    with (
        patch("views.settings.auth.generate_totp_secret", return_value="SYNTHETICSECRET") as generate,
        patch("views.settings.auth.generate_totp_qr_png", return_value=_png()) as qr,
        patch("views.settings.auth.enable_user_totp", return_value=(False, "Kode salah")) as enable,
    ):
        app = AppTest.from_string(script("render_security")).run()
        enable.assert_not_called()
        item(app, "button", "Siapkan Authenticator").click().run()
        assert app.session_state["totp_setup_secret"] == "SYNTHETICSECRET"
        item(app, "text_input", "Kode 6 Digit").set_value("123456")
        item(app, "button", "Aktifkan 2FA").click().run()
        enable.assert_called_once_with(7, "SYNTHETICSECRET", "123456")
        assert app.error[0].value == "Kode salah"
        assert app.session_state["totp_setup_secret"] == "SYNTHETICSECRET"
        enable.return_value = (True, "Aktif")
        item(app, "button", "Aktifkan 2FA").click().run()
        assert "totp_setup_secret" not in app.session_state and not app.exception
        generate.assert_called_once()
        qr.assert_called()


def test_totp_disable_requires_current_password():
    with patch(
        "views.settings.auth.disable_user_totp", return_value=(False, "Password tidak sesuai.")
    ) as disable:
        app = AppTest.from_string(script("render_security", {**USER, "totp_enabled": True})).run()
        item(app, "text_input", "Password untuk Menonaktifkan 2FA").set_value("Current secret!")
        item(app, "button", "Nonaktifkan 2FA").click().run()
        disable.assert_called_once_with(7, "Current secret!")
        assert app.error[0].value == "Password tidak sesuai."


@pytest.mark.parametrize(
    "label,method,arguments",
    [
        (
            "Daftarkan Akun",
            "admin_register_user",
            (
                7,
                "fresh.test",
                "Petugas Baru",
                "Temporary secret 2026!",
                "petugas",
                "Pilihan Uji",
                ["Pilihan Uji"],
            ),
        ),
        ("Simpan Mapping", "admin_set_officer_mapping", (7, 8, "Pilihan Uji", ["Pilihan Uji"])),
        ("Simpan Peran", "admin_update_user_role", (7, "other.test", "admin")),
        ("Nonaktifkan Akun", "admin_set_user_active", (7, "other.test", False)),
        ("Cabut Seluruh Sesi Pengguna", "admin_force_logout_user", (7, "other.test")),
        (
            "Reset dan Cabut Sesi Lama",
            "admin_reset_user_password",
            (7, "other.test", "Temporary new secret!", "Temporary new secret!"),
        ),
    ],
)
def test_admin_ui_submits_exact_account_identity_and_selected_mapping(label, method, arguments):
    with (
        patch("views.settings.auth.list_users_with_sessions", return_value=USERS),
        patch("modules.google_form_handler.officer_choices", return_value=("Pilihan Uji",)),
        patch(
            "views.settings.auth." + method, return_value=(False, "Ditolak oleh validasi server.")
        ) as operation,
    ):
        app = AppTest.from_string(script("render_admin_users", ADMIN)).run()
        if label == "Daftarkan Akun":
            for field, value in [
                ("Nama Lengkap Petugas", "Petugas Baru"),
                ("Username Baru", "fresh.test"),
                ("Password Sementara", "Temporary secret 2026!"),
            ]:
                item(app, "text_input", field).set_value(value)
            item(app, "selectbox", "Pilihan Petugas Google Form").set_value("Pilihan Uji")
        if label == "Simpan Peran":
            item(app, "selectbox", "Peran Akun").set_value("admin")
        if label == "Reset dan Cabut Sesi Lama":
            item(app, "text_input", "Password Sementara Baru").set_value("Temporary new secret!")
            item(app, "text_input", "Ulangi Password Sementara").set_value("Temporary new secret!")
        item(app, "button", label).click().run()
        operation.assert_called_once_with(*arguments)
        assert not app.exception and app.error[0].value == "Ditolak oleh validasi server."


def test_empty_users_and_unavailable_mapping_remain_safe():
    with (
        patch("views.settings.auth.list_users_with_sessions", return_value=[]),
        patch("modules.google_form_handler.officer_choices", return_value=()),
    ):
        app = AppTest.from_string(script("render_admin_users", ADMIN)).run()
        assert not app.exception and not any(w.label == "Kelola Pengguna" for w in app.selectbox)
    with (
        patch(
            "views.settings.auth.list_users_with_sessions", return_value=[{**USERS[0], "is_active": False}]
        ),
        patch("modules.google_form_handler.officer_choices", return_value=()),
        patch("views.settings.auth.admin_set_user_active", return_value=(False, "Ditolak")) as active,
    ):
        app = AppTest.from_string(script("render_admin_users", ADMIN)).run()
        assert any("Daftar Petugas" in w.value for w in app.warning)
        item(app, "button", "Aktifkan Akun").click().run()
        active.assert_called_once_with(7, "other.test", True)


@pytest.mark.parametrize("failure", [False, True])
def test_session_reassignment_is_explicit_and_records_reason(failure):
    service = Mock()
    service.admin_sessions.return_value = [
        {"id": 42, "box_number": "00373", "assigned_user_id": 7, "status": "ACTIVE", "next_file_number": 1}
    ]
    if failure:
        service.reassign_session.side_effect = ValueError("Pengiriman belum direkonsiliasi.")
    source = "from views.settings import render_session_admin\nfrom test_account_ui_recovery import SERVICE,ADMIN\nrender_session_admin(SERVICE,ADMIN)"
    global SERVICE
    SERVICE = service
    with patch("views.settings.auth.list_users_with_sessions", return_value=USERS):
        app = AppTest.from_string(source).run()
        item(app, "text_input", "Alasan Pergantian Petugas").set_value("Pergantian petugas yang disetujui")
        item(app, "button", "Catat Pergantian Penanggung Jawab").click().run()
        service.reassign_session.assert_called_once_with(42, 7, 8, "Pergantian petugas yang disetujui")
        assert not app.exception
        if failure:
            assert app.error[0].value == "Pengiriman belum direkonsiliasi."
    service.admin_sessions.return_value = []
    with patch("views.settings.auth.list_users_with_sessions", return_value=USERS):
        assert not AppTest.from_string(source).run().exception


def test_officer_cannot_render_admin_controls_and_bad_form_config_is_actionable():
    service = Mock()
    global SERVICE
    SERVICE = service
    source = "from views.settings import render_settings\nfrom test_account_ui_recovery import SERVICE,USER\nrender_settings(SERVICE,USER)"
    with patch("views.settings.render_security"):
        app = AppTest.from_string(source).run()
        assert not any(w.label == "Menu Administrator" for w in app.selectbox)
    source = "from views.settings import render_settings\nfrom test_account_ui_recovery import SERVICE,ADMIN\nrender_settings(SERVICE,ADMIN)"
    with (
        patch("views.settings.render_security"),
        patch("views.settings.render_admin_users"),
        patch("views.dashboard.ai_status", return_value={"available": False}),
        patch("modules.google_form_handler.form_mapping", side_effect=ValueError("Mapping belum valid.")),
    ):
        app = AppTest.from_string(source).run()
        item(app, "selectbox", "Menu Administrator").set_value("Status AI dan Sistem").run()
        assert not app.exception and app.warning[0].value == "Mapping belum valid."


def test_successful_mapping_update_sets_flash_without_displaying_an_error():
    with (
        patch("views.settings.auth.list_users_with_sessions", return_value=USERS),
        patch("modules.google_form_handler.officer_choices", return_value=("Pilihan Uji",)),
        patch(
            "views.settings.auth.admin_set_officer_mapping",
            return_value=(True, "Mapping berhasil diperbarui."),
        ) as update,
    ):
        app = AppTest.from_string(script("render_admin_users", ADMIN)).run()
        item(app, "button", "Simpan Mapping").click().run()
        update.assert_called_once()
        assert app.session_state["flash_message"] == "Mapping berhasil diperbarui."
        assert not app.error and not app.exception


@pytest.mark.parametrize(
    "section", ["Sesi Boks", "Status AI dan Sistem", "Audit Log", "Backup dan Restore", "Layanan Arsip"]
)
def test_admin_menu_routes_operations_through_authorized_service_boundaries(section):
    global SERVICE
    SERVICE = Mock()
    source = "from views.settings import render_settings\nfrom test_account_ui_recovery import SERVICE,ADMIN\nrender_settings(SERVICE,ADMIN)"
    with (
        patch("views.settings.render_security"),
        patch("views.settings.render_admin_users"),
        patch("views.settings.render_session_admin") as sessions,
        patch("views.dashboard.ai_status", return_value={"available": False}),
        patch("modules.google_form_handler.form_mapping", return_value={"verified_at": "2026-11-15"}),
        patch("modules.db_manager.get_audit_logs", return_value=[]) as audit,
        patch("views.services.render_services") as services,
    ):
        app = AppTest.from_string(source).run()
        item(app, "selectbox", "Menu Administrator").set_value(section).run()
        assert not app.exception
        if section == "Sesi Boks":
            sessions.assert_called_once_with(SERVICE, ADMIN)
        elif section == "Status AI dan Sistem":
            assert any("2026-11-15" in caption.value for caption in app.caption)
        elif section == "Audit Log":
            audit.assert_called_once_with(limit=300)
        elif section == "Backup dan Restore":
            assert any("--admin-id 7 --revoke-sessions" in code.value for code in app.code)
        else:
            services.assert_called_once_with(ADMIN)
