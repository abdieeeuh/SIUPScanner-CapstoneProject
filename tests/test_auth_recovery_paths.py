"""Authentication recovery boundaries against synthetic accounts and scripted SQL."""

import os
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from streamlit.testing.v1 import AppTest

from modules import auth_manager as auth
from test_auth import database


IDENTITY = {
    "id": 7,
    "username": "operator.test",
    "full_name": "Petugas Uji",
    "role": "petugas",
    "totp_enabled": False,
}
ACTIVE_ADMIN = {"role": "admin", "is_active": 1}
BOOTSTRAP = {
    "ARSIP_BOOTSTRAP_USERNAME": "initialadmin",
    "ARSIP_BOOTSTRAP_PASSWORD": "Local bootstrap secret!",
    "ARSIP_BOOTSTRAP_FULL_NAME": "Administrator Uji",
}


def widget(app, kind, label):
    return next(item for item in getattr(app, kind) if item.label == label)


def test_totp_uri_encodes_identity_and_qr_dependency_failure_is_optional():
    secret = auth.generate_totp_secret()
    uri = auth.build_totp_uri("operator uji", secret)
    parsed = urlparse(uri)
    assert parsed.scheme == "otpauth" and "%20" in parsed.path
    assert parse_qs(parsed.query)["secret"] == [secret]
    assert auth.generate_totp_qr_png("operator uji", secret).startswith(b"\x89PNG\r\n")
    with patch.dict("sys.modules", {"qrcode": None}):
        assert auth.generate_totp_qr_png("operator", secret) is None
    assert not auth.verify_totp_code("invalid!", "123456", for_time=120)
    assert auth.is_default_admin_active() is False


def test_schema_readiness_rejects_missing_migration_without_seeding_accounts():
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = None
    with patch.object(auth, "get_connection") as connect:
        connect.return_value.__enter__.return_value = connection
        with pytest.raises(RuntimeError, match="Skema belum siap"):
            auth.init_auth_db()
    assert all(call.args[0].startswith("SELECT") for call in cursor.execute.call_args_list)


@pytest.mark.parametrize(
    "username,name,password",
    [
        ("x", "Petugas Uji", "Long private secret!"),
        ("valid.user", "X", "Long private secret!"),
        ("valid.user", "Petugas Uji", "short"),
    ],
)
def test_registration_rejects_invalid_identity_or_password_before_database(username, name, password):
    with patch.object(auth, "get_connection") as connect:
        assert not auth.admin_register_user(1, username, name, password)[0]
        connect.assert_not_called()


def test_duplicate_account_and_unverified_officer_mapping_do_not_write():
    with database([ACTIVE_ADMIN, {"id": 7}]) as (cursor, connection):
        assert not auth.admin_register_user(1, "existing.test", "Petugas Uji", "Long private secret!")[0]
        assert not any("INSERT INTO users" in call.args[0] for call in cursor.execute.call_args_list)
        connection.commit.assert_not_called()
    with patch.object(auth, "get_connection") as connect:
        assert not auth.admin_set_officer_mapping(1, 7, "Unverified option", ["Other option"])[0]
        connect.assert_not_called()


def test_bootstrap_locked_or_failed_never_exposes_credentials():
    with patch.dict(os.environ, BOOTSTRAP), database([{"acquired": 0}]) as (cursor, connection):
        assert not auth.bootstrap_admin_from_env()[0]
        connection.commit.assert_not_called()
        assert not any("INSERT" in call.args[0] for call in cursor.execute.call_args_list)
    with (
        patch.dict(os.environ, BOOTSTRAP),
        patch.object(auth, "get_connection", side_effect=RuntimeError("Sensitive database credential")),
    ):
        ok, message = auth.bootstrap_admin_from_env()
        assert not ok and "Sensitive" not in message


@pytest.mark.parametrize(
    "username,password",
    [("bad user", "password"), ("operator", ""), ("operator", None), ("operator", "x" * 1025)],
)
def test_malformed_login_never_queries_database(username, password):
    with patch.object(auth, "get_connection") as connect:
        assert auth.authenticate_user(username, password)[:2] == (False, None)
        connect.assert_not_called()


def test_account_listing_returns_safe_identities_and_recovers_from_database_failure():
    row = {**IDENTITY, "password_hash": "sensitive hash", "totp_secret": "sensitive secret"}
    with database() as (cursor, _):
        cursor.fetchall.return_value = [row]
        assert auth.list_users() == [{**IDENTITY, "google_form_officer": None, "must_change_password": False}]
    with patch.object(auth, "get_connection", side_effect=RuntimeError("Sensitive database credential")):
        assert auth.list_users() == []
        assert auth.list_users_with_sessions() == []
        assert auth.validate_session_token("opaque-token-long-enough") is None
        with patch.object(auth, "verify_totp_code", return_value=True):
            result = auth.enable_user_totp(7, "SECRET", "123456")
            assert not result[0] and "Sensitive" not in result[1]


@pytest.mark.parametrize(
    "operation",
    [
        lambda: auth.admin_reset_user_password(1, "target", "short", "short"),
        lambda: auth.admin_reset_user_password(1, "target", "Long private secret!", "different"),
        lambda: auth.change_user_password(7, "old", "short", "short"),
        lambda: auth.change_user_password(7, "old", "Long private secret!", "different"),
        lambda: auth.change_user_password(
            7, "Long private secret!", "Long private secret!", "Long private secret!"
        ),
        lambda: auth.update_user_profile(7, "x"),
        lambda: auth.admin_update_user_role(1, "target", "superuser"),
    ],
)
def test_invalid_account_changes_do_not_open_database(operation):
    with patch.object(auth, "get_connection") as connect:
        assert not operation()[0]
        connect.assert_not_called()


@pytest.mark.parametrize(
    "operation",
    [
        lambda: auth.admin_reset_user_password(1, "unknown", "Long private secret!", "Long private secret!"),
        lambda: auth.admin_update_user_role(1, "unknown", "admin"),
        lambda: auth.admin_set_user_active(1, "unknown", False),
    ],
)
def test_administrative_change_rejects_missing_target_without_audit_or_mutation(operation):
    with database([ACTIVE_ADMIN, None]) as (cursor, connection):
        assert not operation()[0]
        assert not any(
            call.args[0].startswith(("UPDATE", "DELETE", "INSERT")) for call in cursor.execute.call_args_list
        )
        connection.commit.assert_not_called()


def test_last_active_administrator_cannot_be_disabled_by_another_administrator():
    with database([ACTIVE_ADMIN, {"id": 8, "role": "admin"}]) as (cursor, connection):
        cursor.fetchall.return_value = [{"id": 8}]
        assert not auth.admin_set_user_active(1, "other.admin", False)[0]
        connection.commit.assert_not_called()


def test_profile_update_is_parameterized_and_bulk_session_revocation_commits():
    with database() as (cursor, connection):
        assert auth.update_user_profile(7, "  Petugas   Uji  ") == (
            True,
            "Petugas Uji",
            "Nama profil diperbarui.",
        )
        cursor.execute.assert_called_once_with(
            "UPDATE users SET full_name = %s WHERE id = %s AND is_active = 1", ("Petugas Uji", 7)
        )
        connection.commit.assert_called_once()
    with database() as (cursor, connection):
        auth.revoke_all_user_sessions(7)
        cursor.execute.assert_called_once_with("DELETE FROM user_sessions WHERE user_id = %s", (7,))
        connection.commit.assert_called_once()


def test_revoked_session_discards_previous_officer_document_state_but_preserves_pending_totp():
    source = "from views.login import current_user\ncurrent_user()"
    with patch("views.login.auth.validate_session_token", return_value=None) as validate:
        app = AppTest.from_string(source)
        app.session_state["session_token"] = "previous-token-long-enough"
        app.session_state["auth_user"] = IDENTITY
        app.session_state["private_document"] = "must disappear"
        app.session_state["pending_2fa_user"] = IDENTITY
        app.session_state["pending_2fa_at"] = 100
        app.run()
        validate.assert_called_once_with("previous-token-long-enough")
        assert "private_document" not in app.session_state and "auth_user" not in app.session_state
        assert app.session_state["pending_2fa_user"] == IDENTITY


def test_logout_revokes_persistent_token_and_clears_all_browser_state():
    source = "import streamlit as st\nfrom views.login import logout\nif st.session_state.get('session_token'): logout()"
    with patch("views.login.auth.revoke_session_token") as revoke:
        app = AppTest.from_string(source)
        app.session_state["session_token"] = "opaque-token-long-enough"
        app.session_state["private_document"] = "must disappear"
        app.run()
        revoke.assert_called_once_with("opaque-token-long-enough")
        assert "session_token" not in app.session_state and "private_document" not in app.session_state


def test_login_session_database_failure_keeps_user_unauthenticated():
    source = "from views.login import render_login\nrender_login()"
    with (
        patch("views.login.auth.authenticate_user", return_value=(True, IDENTITY, "ok")),
        patch("views.login.auth.create_user_session", side_effect=RuntimeError("Sensitive database secret")),
    ):
        app = AppTest.from_string(source).run()
        widget(app, "text_input", "Username").set_value("operator.test")
        widget(app, "text_input", "Password").set_value("Private secret!")
        widget(app, "button", "Masuk").click().run()
        assert "session_token" not in app.session_state and not app.exception
        assert app.error and "Sensitive" not in app.error[0].value


def test_totp_login_is_separate_from_password_and_failed_code_can_be_retried():
    source = "from views.login import render_login\nrender_login()"
    account = {**IDENTITY, "totp_enabled": True}
    with (
        patch("views.login.auth.authenticate_user", return_value=(True, account, "ok")),
        patch("views.login.auth.create_user_session", return_value="new-opaque-token-long-enough") as create,
        patch("views.login.auth.verify_user_totp", return_value=(False, "Kode salah")) as verify,
    ):
        app = AppTest.from_string(source).run()
        widget(app, "text_input", "Username").set_value("operator.test")
        widget(app, "text_input", "Password").set_value("Private secret!")
        widget(app, "button", "Masuk").click().run()
        create.assert_not_called()
        widget(app, "text_input", "Kode Authenticator").set_value("123456")
        widget(app, "button", "Verifikasi dan Masuk").click().run()
        verify.assert_called_once_with(7, "123456")
        assert app.error[0].value == "Kode salah" and "session_token" not in app.session_state
        app.session_state["previous_document"] = "must disappear"
        verify.return_value = (True, "ok")
        widget(app, "button", "Verifikasi dan Masuk").click().run()
        create.assert_called_once_with(7)
        assert app.session_state["session_token"] == "new-opaque-token-long-enough"
        assert app.session_state["auth_user"] == account and "previous_document" not in app.session_state


def test_totp_login_can_return_to_password_and_expired_challenge_cannot_be_submitted():
    with patch("views.login.auth.verify_user_totp") as verify:
        app = AppTest.from_string("from views.login import render_login\nrender_login()")
        app.session_state["pending_2fa_user"] = IDENTITY
        app.session_state["pending_2fa_at"] = 0
        app.run()
        assert any(item.label == "Username" for item in app.text_input)
        verify.assert_not_called()
        import time

        app.session_state["pending_2fa_user"] = IDENTITY
        app.session_state["pending_2fa_at"] = time.time()
        app.run()
        widget(app, "button", "Kembali ke Login").click().run()
        assert "pending_2fa_user" not in app.session_state
        assert any(item.label == "Username" for item in app.text_input)


def test_revocation_deletes_only_hashed_token_and_normalizes_administrator_list():
    with database() as (cursor, connection):
        auth.revoke_session_token("synthetic-private-token")
        cursor.execute.assert_called_once_with(
            "DELETE FROM user_sessions WHERE token_hash = %s",
            (auth._hash_session_token("synthetic-private-token"),),
        )
        connection.commit.assert_called_once()
    with database() as (cursor, _):
        cursor.fetchall.return_value = [
            {**IDENTITY, "id": "7", "is_active": 1, "totp_enabled": 0, "active_sessions": None}
        ]
        rows = auth.list_users_with_sessions()
        assert rows[0]["id"] == 7 and rows[0]["active_sessions"] == 0
        assert rows[0]["is_active"] is True and rows[0]["totp_enabled"] is False


def test_current_user_reloads_server_authority_instead_of_cached_admin_role():
    with patch("views.login.auth.validate_session_token", return_value=IDENTITY):
        app = AppTest.from_string("from views.login import current_user\ncurrent_user()")
        app.session_state["session_token"] = "opaque-token-long-enough"
        app.session_state["auth_user"] = {**IDENTITY, "role": "admin"}
        app.run()
        assert app.session_state["auth_user"] == IDENTITY


def test_invalid_password_login_displays_safe_error_without_creating_session():
    with (
        patch(
            "views.login.auth.authenticate_user", return_value=(False, None, "Username atau password salah.")
        ),
        patch("views.login.auth.create_user_session") as create,
    ):
        app = AppTest.from_string("from views.login import render_login\nrender_login()").run()
        widget(app, "text_input", "Username").set_value("operator.test")
        widget(app, "text_input", "Password").set_value("incorrect secret")
        widget(app, "button", "Masuk").click().run()
        assert app.error[0].value == "Username atau password salah."
        create.assert_not_called()


def test_bootstrap_cli_without_explicit_credentials_exits_without_database(capsys):
    import runpy

    with (
        patch.dict(os.environ, {}, clear=True),
        patch("sys.argv", ["auth_manager", "bootstrap-admin"]),
        patch("modules.db_manager.get_connection") as connect,
    ):
        with pytest.raises(SystemExit) as exit_info:
            runpy.run_path(auth.__file__, run_name="__main__")
        assert exit_info.value.code == 1
        assert "ARSIP_BOOTSTRAP_USERNAME" in capsys.readouterr().out
        connect.assert_not_called()
