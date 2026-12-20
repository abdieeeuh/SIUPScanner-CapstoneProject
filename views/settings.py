"""Account security and server-authorized administration."""
from __future__ import annotations

import streamlit as st
from modules import auth_manager as auth
from views.common import flash, show_error
from views.login import logout


def password_form(user: dict) -> None:
    with st.form("change_password"):
        current = st.text_input("Password Saat Ini", type="password")
        new = st.text_input("Password Baru", type="password", help="Minimal 12 karakter, gabungkan huruf dan angka.")
        confirmation = st.text_input("Konfirmasi Password Baru", type="password")
        submitted = st.form_submit_button("Perbarui Password", type="primary")
    if submitted:
        ok, message = auth.change_user_password(user["id"], current, new, confirmation)
        if ok:
            logout()
        else:
            st.error(message)


def _result(result: tuple[bool, str]) -> None:
    ok, message = result
    if ok:
        flash(message)
    st.error(message)


def render_security(user: dict) -> None:
    st.subheader("Keamanan Akun")
    password_form(user)
    with st.expander("Verifikasi Authenticator (2FA)"):
        if user.get("totp_enabled"):
            st.success("Authenticator aktif.")
            with st.form("disable_totp"):
                password = st.text_input("Password untuk Menonaktifkan 2FA", type="password")
                submitted = st.form_submit_button("Nonaktifkan 2FA")
            if submitted:
                _result(auth.disable_user_totp(user["id"], password))
        else:
            if st.button("Siapkan Authenticator"):
                st.session_state["totp_setup_secret"] = auth.generate_totp_secret()
            secret = st.session_state.get("totp_setup_secret")
            if secret:
                qr = auth.generate_totp_qr_png(user["username"], secret)
                if qr:
                    st.image(qr, width=210)
                st.caption("Kunci manual (simpan secara privat):")
                st.code(secret, language=None)
                with st.form("enable_totp"):
                    code = st.text_input("Kode 6 Digit", max_chars=6)
                    submitted = st.form_submit_button("Aktifkan 2FA")
                if submitted:
                    ok, message = auth.enable_user_totp(user["id"], secret, code)
                    if ok:
                        st.session_state.pop("totp_setup_secret", None)
                        flash(message)
                    st.error(message)


def render_admin_users(user: dict) -> None:
    from modules.google_form_handler import officer_choices
    choices = list(officer_choices())
    users = auth.list_users_with_sessions()
    st.dataframe([{"Username": row["username"], "Nama": row["full_name"], "Peran": row["role"],
                   "Aktif": row["is_active"], "Sesi aktif": row["active_sessions"],
                   "Mapping tersedia": bool(row.get("google_form_officer"))} for row in users], hide_index=True)
    with st.expander("Daftarkan Pengguna"):
        with st.form("register_admin"):
            fullname = st.text_input("Nama Lengkap Petugas", max_chars=150)
            username = st.text_input("Username Baru", max_chars=32)
            password = st.text_input("Password Sementara", type="password")
            role = st.selectbox("Peran Pengguna Baru", ["petugas", "admin"])
            mapping = st.selectbox("Pilihan Petugas Google Form", [None, *choices],
                                    format_func=lambda value: value or "Belum diatur · draft lokal saja")
            submitted = st.form_submit_button("Daftarkan Akun")
        if submitted:
            _result(auth.admin_register_user(user["id"], username, fullname, password, role, mapping, choices))
    if not users:
        return
    ids = [row["id"] for row in users]
    selected = st.selectbox("Kelola Pengguna", ids, format_func=lambda value:
                            next(row["full_name"] + " (@" + row["username"] + ")" for row in users if row["id"] == value))
    target = next(row for row in users if row["id"] == selected)
    with st.form(f"mapping:{selected}"):
        mapping = st.selectbox("Mapping Petugas yang Diverifikasi", [None, *choices],
                                index=choices.index(target["google_form_officer"]) + 1 if target.get("google_form_officer") in choices else 0,
                                format_func=lambda value: value or "Belum diatur")
        submitted = st.form_submit_button("Simpan Mapping")
    if submitted:
        _result(auth.admin_set_officer_mapping(user["id"], selected, mapping, choices))
    if not choices:
        st.warning("Daftar Petugas belum tersedia secara lokal. Administrator perlu menjalankan verifikasi form sebelum mengatur mapping.")
    with st.expander("Peran, Status, dan Sesi Pengguna"):
        role = st.selectbox("Peran Akun", ["petugas", "admin"], index=int(target["role"] == "admin"), key=f"role:{selected}")
        if st.button("Simpan Peran"):
            _result(auth.admin_update_user_role(user["id"], target["username"], role))
        if st.button("Nonaktifkan Akun" if target["is_active"] else "Aktifkan Akun"):
            _result(auth.admin_set_user_active(user["id"], target["username"], not target["is_active"]))
        if st.button("Cabut Seluruh Sesi Pengguna"):
            _result(auth.admin_force_logout_user(user["id"], target["username"]))
    with st.expander("Reset Password Sementara"):
        with st.form(f"reset:{selected}"):
            password = st.text_input("Password Sementara Baru", type="password")
            confirmation = st.text_input("Ulangi Password Sementara", type="password")
            submitted = st.form_submit_button("Reset dan Cabut Sesi Lama")
        if submitted:
            _result(auth.admin_reset_user_password(user["id"], target["username"], password, confirmation))


def render_session_admin(service, user: dict) -> None:
    users = auth.list_users_with_sessions()
    sessions = service.admin_sessions(user["id"])
    if not sessions:
        st.caption("Tidak ada sesi boks yang sedang dikerjakan.")
        return
    st.dataframe([{key: row.get(key) for key in ("id", "box_number", "assigned_user_id", "status", "next_file_number")}
                  for row in sessions], hide_index=True)
    with st.form("reassign_session"):
        selected = st.selectbox("Sesi Boks", [row["id"] for row in sessions])
        new_user = st.selectbox("Petugas Pengganti", [row["id"] for row in users if row["is_active"]],
                                format_func=lambda value: next(row["full_name"] for row in users if row["id"] == value))
        reason = st.text_input("Alasan Pergantian Petugas", max_chars=500)
        submitted = st.form_submit_button("Catat Pergantian Penanggung Jawab")
    if submitted:
        try:
            service.reassign_session(selected, user["id"], new_user, reason)
            flash("Penanggung jawab sesi diperbarui. Identitas arsip historis dipertahankan.")
        except Exception as exc:
            show_error(exc)

    frozen = [row for row in sessions if row.get('submission_mode') == 'BOX_BATCH'
              and row.get('workflow_stage') not in ('COLLECTING', 'CLOSED')]
    if frozen:
        with st.expander("Pemulihan Batch oleh Administrator"):
            selected = st.selectbox("Batch Boks yang Dipulihkan", [row['id'] for row in frozen], key='takeover_batch')
            reason = st.text_input("Alasan Pengambilalihan Batch", max_chars=500)
            if st.button("Catat Pengambilalihan Batch", disabled=len(reason.strip()) < 8):
                try:
                    service.takeover_batch(selected, user['id'], reason)
                    flash("Pengambilalihan batch tercatat; identitas petugas historis dipertahankan.")
                except Exception as exc:
                    show_error(exc)
            if next(row for row in frozen if row['id'] == selected).get('batch_dispatch_user_id') == user['id']:
                from views.scanner import render_box_batch
                render_box_batch(service, user, selected)


def render_settings(service, user: dict) -> None:
    st.title("Pengaturan")
    st.write(f"**{user['full_name']}** · {user['role']}")
    render_security(user)
    if user["role"] != "admin":
        return
    st.subheader("Administrasi")
    section = st.selectbox("Menu Administrator", ["Pengguna dan Mapping", "Sesi Boks", "Status AI dan Sistem", "Audit Log", "Backup dan Restore", "Layanan Arsip"])
    if section == "Pengguna dan Mapping":
        render_admin_users(user)
    elif section == "Sesi Boks":
        render_session_admin(service, user)
    elif section == "Status AI dan Sistem":
        from views.dashboard import ai_status
        from modules.google_form_handler import form_mapping
        status = ai_status()
        st.json(status)
        try:
            mapping = form_mapping()
            st.caption(f"Mapping Google Form diverifikasi: {mapping.get('verified_at', 'belum tercatat')}")
        except ValueError as exc:
            st.warning(str(exc))
        st.caption("Konfigurasi runtime dibaca dari .env. Restart aplikasi setelah perubahan. Dokumen hanya diproses melalui Ollama lokal.")
    elif section == "Audit Log":
        from modules.db_manager import get_audit_logs
        st.dataframe(get_audit_logs(limit=300), hide_index=True, use_container_width=True)
    elif section == "Backup dan Restore":
        st.info("Backup lengkap dan restore dijalankan oleh administrator di komputer server dalam mode pemeliharaan.")
        st.code(f"ARSIP_MAINTENANCE=true python -m migrations.backup create backup_arsip.zip --admin-id {user['id']} --revoke-sessions", language="bash")
        st.caption("Hentikan aplikasi dan cabut semua sesi login sebelum backup. Ikuti prosedur backup/restore pada README; restore hanya ke database kosong.")
    elif section == "Layanan Arsip":
        from views.services import render_services
        render_services(user)
