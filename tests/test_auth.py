"""Authentication tests use isolated scripted connections; never touch live MySQL."""
import os
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from modules import auth_manager as auth


@contextmanager
def database(rows=()):
    cursor = MagicMock()
    cursor.fetchone.side_effect = list(rows)
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    with patch.object(auth, 'get_connection') as get_connection, patch.object(auth, 'init_auth_db'):
        get_connection.return_value.__enter__.return_value = connection
        yield cursor, connection


class PasswordTests(unittest.TestCase):
    def test_password_hash_is_salted_and_verifies_legacy(self):
        hashed = auth._hash_password('Secure test 123!')
        self.assertTrue(auth._verify_password('Secure test 123!', hashed))
        self.assertFalse(auth._verify_password('incorrect', hashed))
        self.assertNotEqual(hashed, auth._hash_password('Secure test 123!'))
        legacy = 'pbkdf2_sha256$200000$00112233445566778899aabbccddeeff$' + __import__('hashlib').pbkdf2_hmac('sha256', b'legacy', bytes.fromhex('00112233445566778899aabbccddeeff'), 200000).hex()
        self.assertTrue(auth._verify_password('legacy', legacy))

    def test_rejects_corrupt_or_unbounded_hash(self):
        for value in ('not-a-hash', 'unknown$1$00$00', 'pbkdf2_sha256$0$00$00', 'pbkdf2_sha256$9999999999$00$00', None):
            self.assertFalse(auth._verify_password('test', value))

    def test_password_policy(self):
        self.assertFalse(auth.validate_new_password('short')[0])
        self.assertFalse(auth.validate_new_password('a' * 1025)[0])
        self.assertTrue(auth.validate_new_password('A long unique passphrase')[0])

    def test_rfc6238_known_vector(self):
        self.assertEqual(auth.generate_totp_code('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ', 59), '287082')
        self.assertTrue(auth.verify_totp_code('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ', '287082', for_time=59))
        self.assertFalse(auth.verify_totp_code('BAD', 'abcdef', for_time=59))


class AccountTests(unittest.TestCase):
    def test_init_never_seeds_default_account(self):
        with patch.object(auth, 'get_connection') as connection:
            auth.init_auth_db()
            sql = connection.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value.execute.call_args[0][0]
            self.assertTrue(sql.startswith('SELECT '))
            self.assertNotIn('INSERT',sql)

    def test_public_registration_is_disabled(self):
        with patch.object(auth, 'get_connection') as connection:
            ok, message = auth.register_user('operator', 'Petugas A', 'Strong password 123!', 'Strong password 123!')
            self.assertFalse(ok)
            self.assertIn('administrator', message.lower())
            connection.assert_not_called()

    def test_public_password_reset_cannot_change_credentials(self):
        with patch.object(auth, 'get_connection') as connection:
            self.assertFalse(auth.reset_password_with_totp('admin', '123456', 'Strong password 123!', 'Strong password 123!')[0])
            connection.assert_not_called()

    def test_admin_registration_requires_active_admin(self):
        with database([None]) as (cursor, connection):
            self.assertFalse(auth.admin_register_user(1, 'officer', 'Petugas A', 'Strong password 123!', 'petugas', None)[0])
            self.assertFalse(any('INSERT INTO users' in call.args[0] for call in cursor.execute.call_args_list))

    def test_mapping_must_be_actual_form_option(self):
        for choices in (None, ['Petugas B']):
            with database([{'role': 'admin', 'is_active': 1}]):
                ok, _ = auth.admin_register_user(1, 'officer', 'Petugas A', 'Strong password 123!', 'petugas', 'Petugas A', officer_choices=choices)
                self.assertFalse(ok)

    def test_admin_registration_snapshots_mapping_and_temporary_flag(self):
        with database([{'role': 'admin', 'is_active': 1}, None]) as (cursor, connection):
            ok, message = auth.admin_register_user(1, 'officer', 'Petugas A', 'Strong password 123!', 'petugas', 'Actual option A', officer_choices=['Actual option A'])
            self.assertTrue(ok, message)
            insert = next(call for call in cursor.execute.call_args_list if 'INSERT INTO users' in call.args[0])
            self.assertIn('must_change_password', insert.args[0])
            self.assertIn('Actual option A', insert.args[1])
            connection.commit.assert_called()

    def test_bootstrap_requires_explicit_environment(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(auth, 'get_connection') as connection:
            self.assertFalse(auth.bootstrap_admin_from_env()[0])
            connection.assert_not_called()

    def test_login_rate_limit_prevents_password_attempt(self):
        with database([{'failures': 5, 'locked_until': datetime.now() + timedelta(minutes=5)}]) as (cursor, _):
            ok, user, message = auth.authenticate_user('admin', 'wrong')
            self.assertFalse(ok)
            self.assertIsNone(user)
            self.assertIn('coba', message.lower())
            self.assertFalse(any('FROM users WHERE username' in call.args[0] for call in cursor.execute.call_args_list))

    def test_successful_login_returns_identity_without_secrets(self):
        user = {'id': 2, 'username': 'officer', 'full_name': 'Petugas A', 'role': 'petugas', 'totp_enabled': 0, 'is_active': 1, 'google_form_officer': 'Actual A', 'must_change_password': 1, 'password_hash': auth._hash_password('Strong password 123!')}
        with database([None, user]):
            ok, identity, message = auth.authenticate_user('officer', 'Strong password 123!')
            self.assertTrue(ok, message)
            self.assertEqual(identity['google_form_officer'], 'Actual A')
            self.assertTrue(identity['must_change_password'])
            self.assertNotIn('password_hash', identity)

    def test_inactive_account_cannot_login(self):
        user = {'password_hash': auth._hash_password('Strong password 123!'), 'is_active': 0}
        with database([None, user]):
            self.assertFalse(auth.authenticate_user('officer', 'Strong password 123!')[0])

    def test_database_failure_does_not_leak_credentials(self):
        with patch.object(auth, 'init_auth_db', side_effect=RuntimeError('secret_password')):
            self.assertNotIn('secret_password', auth.authenticate_user('officer', 'pass')[2])

    def test_session_returns_mapping_and_temporary_status(self):
        row = {'id': 2, 'username': 'officer', 'full_name': 'Petugas A', 'role': 'petugas', 'totp_enabled': 0, 'is_active': 1, 'google_form_officer': 'Actual A', 'must_change_password': 1}
        with database([row]) as (cursor, _):
            user = auth.validate_session_token('opaque-session-token-32-characters')
            self.assertEqual(user['google_form_officer'], 'Actual A')
            self.assertTrue(user['must_change_password'])
            query = cursor.execute.call_args.args[0]
            self.assertIn('s.expires_at > NOW()', query)
            self.assertIn('u.is_active = 1', query)

    def test_expired_or_revoked_session_is_rejected(self):
        with database([None]):
            self.assertIsNone(auth.validate_session_token('opaque-session-token-32-characters'))
        self.assertIsNone(auth.validate_session_token('short'))


class GovernanceTests(unittest.TestCase):
    def test_legacy_weak_password_requires_change_without_replacing_hash(self):
        row = {'id': 3, 'username': 'legacy', 'full_name': 'Petugas Lama', 'role': 'petugas', 'totp_enabled': 0, 'is_active': 1, 'password_hash': auth._hash_password('oldpass')}
        with database([None, row]) as (cursor, _):
            ok, user, _ = auth.authenticate_user('legacy', 'oldpass')
            self.assertTrue(ok)
            self.assertTrue(user['must_change_password'])
            self.assertNotIn('must_change_password', row)

    def test_administrative_writes_reject_inactive_admin(self):
        calls = [
            lambda: auth.admin_reset_user_password(1, 'officer', 'New password unique!', 'New password unique!'),
            lambda: auth.admin_set_user_active(1, 'officer', False),
            lambda: auth.admin_update_user_role(1, 'officer', 'admin'),
            lambda: auth.admin_force_logout_user(1, 'officer'),
            lambda: auth.admin_set_officer_mapping(1, 2, None),
        ]
        for operation in calls:
            with database([{'role': 'admin', 'is_active': 0}]) as (cursor, _):
                self.assertFalse(operation()[0])
                self.assertFalse(any(call.args[0].startswith(('UPDATE', 'DELETE', 'INSERT')) for call in cursor.execute.call_args_list))

    def test_last_active_admin_cannot_be_demoted(self):
        with database([{'role': 'admin', 'is_active': 1}, {'id': 1, 'role': 'admin'}]) as (cursor, _):
            cursor.fetchall.return_value = [{'id': 1}]
            self.assertFalse(auth.admin_update_user_role(1, 'admin', 'petugas')[0])

    def test_admin_cannot_disable_self(self):
        with database([{'role': 'admin', 'is_active': 1}, {'id': 1, 'role': 'admin'}]):
            self.assertFalse(auth.admin_set_user_active(1, 'admin', False)[0])

    def test_administrative_changes_are_audited_and_revoke_sessions(self):
        operations = [
            lambda: auth.admin_reset_user_password(1, 'officer', 'New password unique!', 'New password unique!'),
            lambda: auth.admin_set_user_active(1, 'officer', False),
            lambda: auth.admin_update_user_role(1, 'officer', 'admin'),
            lambda: auth.admin_force_logout_user(1, 'officer'),
        ]
        for operation in operations:
            with database([{'role': 'admin', 'is_active': 1}, {'id': 2, 'role': 'petugas'}]) as (cursor, connection):
                self.assertTrue(operation()[0])
                statements = [call.args[0] for call in cursor.execute.call_args_list]
                self.assertTrue(any('audit_logs' in sql for sql in statements))
                self.assertTrue(any('DELETE' in sql and 'user_sessions' in sql for sql in statements))
                connection.commit.assert_called()

    def test_password_change_clears_temporary_status_and_revokes_sessions(self):
        current = auth._hash_password('Old password unique!')
        with database([{'password_hash': current}]) as (cursor, connection):
            self.assertTrue(auth.change_user_password(2, 'Old password unique!', 'New password unique!', 'New password unique!')[0])
            statements = [call.args[0] for call in cursor.execute.call_args_list]
            self.assertTrue(any('must_change_password = 0' in sql for sql in statements))
            self.assertTrue(any('DELETE FROM user_sessions' in sql for sql in statements))
            connection.commit.assert_called_once()

    def test_password_change_rejects_incorrect_old_password(self):
        with database([{'password_hash': auth._hash_password('Old password unique!')}]) as (cursor, _):
            self.assertFalse(auth.change_user_password(2, 'wrong', 'New password unique!', 'New password unique!')[0])
            self.assertFalse(any('UPDATE' in call.args[0] for call in cursor.execute.call_args_list))

    def test_session_token_is_only_persisted_as_hash(self):
        with database([{'id': 2}]) as (cursor, _):
            raw = auth.create_user_session(2)
            insert = next(call for call in cursor.execute.call_args_list if 'INSERT INTO user_sessions' in call.args[0])
            self.assertNotIn(raw, insert.args[1])
            self.assertEqual(insert.args[1][0], auth._hash_session_token(raw))

    def test_inactive_account_cannot_get_session(self):
        with database([None]):
            with self.assertRaises(ValueError):
                auth.create_user_session(2)

    def test_bootstrap_refuses_existing_users_and_releases_lock(self):
        environment = {'ARSIP_BOOTSTRAP_USERNAME': 'initialadmin', 'ARSIP_BOOTSTRAP_PASSWORD': 'Long bootstrap secret!', 'ARSIP_BOOTSTRAP_FULL_NAME': 'Administrator'}
        with patch.dict(os.environ, environment), database([{'acquired': 1}, {'cnt': 2}]) as (cursor, _):
            self.assertFalse(auth.bootstrap_admin_from_env()[0])
            self.assertTrue(any('RELEASE_LOCK' in call.args[0] for call in cursor.execute.call_args_list))
            self.assertFalse(any('INSERT INTO users' in call.args[0] for call in cursor.execute.call_args_list))

    def test_bootstrap_success_requires_no_existing_account(self):
        environment = {'ARSIP_BOOTSTRAP_USERNAME': 'initialadmin', 'ARSIP_BOOTSTRAP_PASSWORD': 'Long bootstrap secret!', 'ARSIP_BOOTSTRAP_FULL_NAME': 'Administrator'}
        with patch.dict(os.environ, environment), database([{'acquired': 1}, {'cnt': 0}]) as (cursor, connection):
            self.assertTrue(auth.bootstrap_admin_from_env()[0])
            connection.commit.assert_called_once()
            insert = next(call for call in cursor.execute.call_args_list if 'INSERT INTO users' in call.args[0])
            self.assertNotIn('Long bootstrap secret!', insert.args[1])

    def test_totp_attempts_are_rate_limited(self):
        with database([{'is_locked': 1}]) as (cursor, _):
            self.assertFalse(auth.verify_user_totp(2, '000000')[0])
            self.assertFalse(any('FROM users' in call.args[0] for call in cursor.execute.call_args_list))

    def test_totp_authentication_checks_active_user(self):
        secret = auth.generate_totp_secret()
        with database([None, {'totp_enabled': 1, 'totp_secret': secret}]) as (cursor, _):
            self.assertTrue(auth.verify_user_totp(2, auth.generate_totp_code(secret))[0])
            self.assertTrue(any('is_active = 1' in call.args[0] for call in cursor.execute.call_args_list))

    def test_totp_enable_requires_valid_code(self):
        with patch.object(auth, 'get_connection') as connection:
            self.assertFalse(auth.enable_user_totp(2, auth.generate_totp_secret(), 'bad')[0])
            connection.assert_not_called()
        secret = auth.generate_totp_secret()
        with database() as (cursor, connection):
            self.assertTrue(auth.enable_user_totp(2, secret, auth.generate_totp_code(secret))[0])
            connection.commit.assert_called()

    def test_totp_disable_requires_password_and_revokes_sessions(self):
        with database([{'password_hash': auth._hash_password('Current password unique!')}]) as (cursor, _):
            self.assertTrue(auth.disable_user_totp(2, 'Current password unique!')[0])
            self.assertTrue(any('DELETE FROM user_sessions' in call.args[0] for call in cursor.execute.call_args_list))
        with database([None]):
            self.assertFalse(auth.disable_user_totp(2, 'wrong')[0])

    def test_mapping_update_does_not_change_archive_history(self):
        with database([{'role': 'admin', 'is_active': 1}]) as (cursor, _):
            self.assertTrue(auth.admin_set_officer_mapping(1, 2, 'Actual officer', ['Actual officer'])[0])
            self.assertFalse(any('UPDATE arsip_siup' in call.args[0] for call in cursor.execute.call_args_list))

    def test_sensitive_database_errors_are_not_returned(self):
        operations = [
            lambda: auth.admin_register_user(1, 'officer', 'Petugas A', 'Long password unique!'),
            lambda: auth.admin_set_officer_mapping(1, 2, None),
            lambda: auth.admin_update_user_role(1, 'officer', 'admin'),
            lambda: auth.admin_set_user_active(1, 'officer', False),
            lambda: auth.admin_force_logout_user(1, 'officer'),
            lambda: auth.admin_reset_user_password(1, 'officer', 'New password unique!', 'New password unique!'),
            lambda: auth.change_user_password(2, 'old', 'New password unique!', 'New password unique!'),
            lambda: auth.update_user_profile(2, 'Petugas A'),
            lambda: auth.verify_user_totp(2, '123456'),
            lambda: auth.disable_user_totp(2, 'old'),
        ]
        for operation in operations:
            with patch.object(auth, 'get_connection', side_effect=RuntimeError('Sensitive credential')):
                result = operation()
                self.assertFalse(result[0])
                self.assertNotIn('Sensitive credential', str(result))


if __name__ == '__main__':
    unittest.main()
