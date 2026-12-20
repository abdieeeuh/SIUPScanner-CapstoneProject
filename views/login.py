"""Existing password + optional TOTP authentication, with server session revalidation."""
from __future__ import annotations

import time
import streamlit as st
from modules import auth_manager as auth


def logout() -> None:
    token = st.session_state.get("session_token", "")
    if token:
        auth.revoke_session_token(token)
    for key in list(st.session_state):
        del st.session_state[key]
    st.rerun()


def current_user() -> dict | None:
    """Do not trust cached role/active state after another admin revokes a session."""
    token = st.session_state.get("session_token", "")
    user = auth.validate_session_token(token) if token else None
    if user is None and (token or st.session_state.get("auth_user")):
        for key in list(st.session_state):
            if str(key) not in {"pending_2fa_user", "pending_2fa_at"}:
                del st.session_state[key]
    else:
        st.session_state["auth_user"] = user
    return user


def _finish_login(user: dict) -> None:
    from views.common import show_error
    try:
        token = auth.create_user_session(int(user["id"]))
        # Drop all document state from any preceding account.
        for key in list(st.session_state):
            del st.session_state[key]
        st.session_state["session_token"] = token
        st.session_state["auth_user"] = user
        st.rerun()
    except Exception as exc:
        show_error(exc)


def render_login() -> None:
    from views.presentation import render_login_visual
    pending = st.session_state.get("pending_2fa_user")
    if pending and time.time() - st.session_state.get("pending_2fa_at", 0) > 300:
        st.session_state.pop("pending_2fa_user", None)
        pending = None
    left, right = st.columns([1.15, 1], gap='large', vertical_alignment='center')
    with left:
        render_login_visual()
    with right, st.container(key='login-panel'):
        st.subheader('Masuk ke ruang kerja')
        st.caption('Gunakan akun petugas yang telah didaftarkan.')
        _render_login_form(pending)


def _render_login_form(pending) -> None:
    if pending:
        with st.form("login_totp"):
            code = st.text_input("Kode Authenticator", max_chars=6)
            submitted = st.form_submit_button("Verifikasi dan Masuk", type="primary")
        if submitted:
            ok, message = auth.verify_user_totp(pending["id"], code)
            if ok:
                _finish_login(pending)
            else:
                st.error(message)
        if st.button("Kembali ke Login"):
            st.session_state.pop("pending_2fa_user", None)
            st.rerun()
        return
    with st.form("login"):
        username = st.text_input("Username", max_chars=64)
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Masuk", type="primary", use_container_width=True)
    if submitted:
        ok, user, message = auth.authenticate_user(username, password)
        if ok and user:
            if user.get("totp_enabled"):
                st.session_state["pending_2fa_user"] = user
                st.session_state["pending_2fa_at"] = time.time()
                st.rerun()
            _finish_login(user)
        else:
            st.error(message)
    st.caption("Akun didaftarkan oleh administrator. Jika lupa password, hubungi administrator.")
