"""Opt-in MariaDB authentication integration tests against an isolated fixture DB.

Run with ARSIP_MYSQL_TEST=1 and MYSQL_DATABASE=arsip_test, MYSQL_USER=arsip_test,
MYSQL_PORT=13306. The schema must have been migrated. No production form is used.
Only UUID-named users created by this suite and their related state are removed.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import unittest
import uuid
from unittest.mock import patch

from modules import auth_manager as auth
from modules import db_manager as db


@unittest.skipUnless(os.getenv('ARSIP_MYSQL_TEST') == '1', 'Set ARSIP_MYSQL_TEST=1 for isolated MariaDB integration')
class MySQLAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (db.MYSQL_DATABASE, db.MYSQL_USER, db.MYSQL_PORT, db.MYSQL_HOST) != ('arsip_test', 'arsip_test', 13306, '127.0.0.1'):
            raise RuntimeError('Refusing integration tests outside isolated arsip_test database on 127.0.0.1:13306')
        cls.password = secrets.token_urlsafe(24)
        cls.password_hash = auth._hash_password(cls.password)
        cls.weak_hash = auth._hash_password('oldpass')

    def setUp(self):
        self.usernames = []
        self.user_ids = []
        self.admin_id, self.admin_name = self.create_user('admin')
        self.officer_id, self.officer_name = self.create_user('petugas')

    def username(self):
        name = 'auth_it_' + uuid.uuid4().hex[:20]
        self.usernames.append(name)
        return name

    def sql(self, query, params=(), fetch=False):
        with db.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
                result = list(cur.fetchall()) if fetch else cur.lastrowid
            conn.commit()
        return result

    def create_user(self, role, weak=False):
        name = self.username()
        identifier = self.sql(
            'INSERT INTO users(username,full_name,password_hash,role,must_change_password) VALUES(%s,%s,%s,%s,0)',
            (name, 'Petugas Test Integrasi', self.weak_hash if weak else self.password_hash, role),
        )
        self.user_ids.append(identifier)
        return identifier, name

    def tearDown(self):
        # Collect registration-created IDs by exact UUID usernames, never broad cleanup.
        if not self.usernames:
            return
        names_sql = ','.join(['%s'] * len(self.usernames))
        rows = self.sql('SELECT id FROM users WHERE username IN (' + names_sql + ')', tuple(self.usernames), fetch=True)
        identifiers = [row['id'] for row in rows]
        identities = [':'.join(('password', name)) for name in self.usernames] + [':'.join(('totp', str(identifier))) for identifier in identifiers]
        keys = [hashlib.sha256(identity.encode()).hexdigest() for identity in identities]
        with db.get_connection() as conn:
            with conn.cursor() as cur:
                if identifiers:
                    markers = ','.join(['%s'] * len(identifiers))
                    cur.execute('DELETE FROM audit_logs WHERE user_id IN (' + markers + ')', tuple(identifiers))
                    cur.execute('DELETE FROM user_sessions WHERE user_id IN (' + markers + ')', tuple(identifiers))
                    cur.execute('DELETE FROM users WHERE id IN (' + markers + ')', tuple(identifiers))
                if keys:
                    markers = ','.join(['%s'] * len(keys))
                    cur.execute('DELETE FROM auth_login_attempts WHERE username_hash IN (' + markers + ')', tuple(keys))
            conn.commit()

    def test_successful_authentication_includes_officer_mapping(self):
        self.sql('UPDATE users SET google_form_officer=%s WHERE id=%s', ('Test form officer option', self.officer_id))
        ok, identity, message = auth.authenticate_user(self.officer_name, self.password)
        self.assertTrue(ok, message)
        self.assertEqual(identity['id'], self.officer_id)
        self.assertEqual(identity['google_form_officer'], 'Test form officer option')
        self.assertFalse(identity['must_change_password'])
        self.assertNotIn('password_hash', identity)

    def test_legacy_weak_password_forces_change_then_revokes_session(self):
        identifier, name = self.create_user('petugas', weak=True)
        ok, identity, message = auth.authenticate_user(name, 'oldpass')
        self.assertTrue(ok, message)
        self.assertTrue(identity['must_change_password'])
        raw = auth.create_user_session(identifier)
        self.assertTrue(auth.validate_session_token(raw)['must_change_password'])
        replacement = 'Replacement integration passphrase 456!'
        ok, message = auth.change_user_password(identifier, 'oldpass', replacement, replacement)
        self.assertTrue(ok, message)
        self.assertIsNone(auth.validate_session_token(raw))
        ok, identity, message = auth.authenticate_user(name, replacement)
        self.assertTrue(ok, message)
        self.assertFalse(identity['must_change_password'])

    def test_inactive_account_rejected_and_session_revoked_at_validation(self):
        token = auth.create_user_session(self.officer_id)
        self.sql('UPDATE users SET is_active=0 WHERE id=%s', (self.officer_id,))
        self.assertFalse(auth.authenticate_user(self.officer_name, self.password)[0])
        self.assertIsNone(auth.validate_session_token(token))
        with self.assertRaises(ValueError):
            auth.create_user_session(self.officer_id)

    def test_rate_limit_is_persistent_and_expiry_allows_retry(self):
        for _ in range(5):
            self.assertFalse(auth.authenticate_user(self.officer_name, 'wrong password')[0])
        ok, identity, message = auth.authenticate_user(self.officer_name, self.password)
        self.assertFalse(ok)
        self.assertIsNone(identity)
        self.assertIn('15 menit', message)
        key = hashlib.sha256(('password:' + self.officer_name).encode()).hexdigest()
        row = self.sql('SELECT failures,locked_until FROM auth_login_attempts WHERE username_hash=%s', (key,), fetch=True)[0]
        self.assertEqual(row['failures'], 5)
        self.assertIsNotNone(row['locked_until'])
        self.sql('UPDATE auth_login_attempts SET locked_until=DATE_SUB(NOW(),INTERVAL 1 SECOND) WHERE username_hash=%s', (key,))
        self.assertTrue(auth.authenticate_user(self.officer_name, self.password)[0])
        self.assertEqual(self.sql('SELECT failures FROM auth_login_attempts WHERE username_hash=%s', (key,), fetch=True), [])

    def test_bootstrap_refuses_existing_accounts_without_changes(self):
        proposed_name = self.username()
        env = {'ARSIP_BOOTSTRAP_USERNAME': proposed_name, 'ARSIP_BOOTSTRAP_PASSWORD': self.password, 'ARSIP_BOOTSTRAP_FULL_NAME': 'Test bootstrap administrator'}
        with patch.dict(os.environ, env):
            ok, message = auth.bootstrap_admin_from_env()
        self.assertFalse(ok)
        self.assertIn('akun sudah tersedia', message)
        self.assertEqual(self.sql('SELECT id FROM users WHERE username=%s', (proposed_name,), fetch=True), [])

    def test_admin_registration_and_mapping_are_persisted_with_audit(self):
        name = self.username()
        ok, message = auth.admin_register_user(self.admin_id, name, 'Petugas Baru', self.password, 'petugas', 'Test verified option', ['Test verified option'])
        self.assertTrue(ok, message)
        rows = self.sql('SELECT id,google_form_officer,must_change_password FROM users WHERE username=%s', (name,), fetch=True)
        self.assertEqual(len(rows), 1)
        identifier = rows[0]['id']
        self.assertEqual(rows[0]['google_form_officer'], 'Test verified option')
        self.assertEqual(rows[0]['must_change_password'], 1)
        ok, message = auth.admin_set_officer_mapping(self.admin_id, identifier, 'Test updated option', ['Test updated option'])
        self.assertTrue(ok, message)
        self.assertEqual(self.sql('SELECT google_form_officer FROM users WHERE id=%s', (identifier,), fetch=True)[0]['google_form_officer'], 'Test updated option')
        events = self.sql('SELECT action FROM audit_logs WHERE user_id=%s', (self.admin_id,), fetch=True)
        self.assertIn('USER_REGISTER', [event['action'] for event in events])
        self.assertIn('OFFICER_MAPPING', [event['action'] for event in events])

    def test_non_administrator_cannot_register_an_account(self):
        proposed_name = self.username()
        self.assertFalse(auth.admin_register_user(self.officer_id, proposed_name, 'Petugas Ditolak', self.password)[0])
        self.assertEqual(self.sql('SELECT id FROM users WHERE username=%s', (proposed_name,), fetch=True), [])

    def test_session_expiry_and_explicit_revocation(self):
        token = auth.create_user_session(self.officer_id)
        self.assertEqual(auth.validate_session_token(token)['id'], self.officer_id)
        self.sql('UPDATE user_sessions SET expires_at=DATE_SUB(NOW(),INTERVAL 1 SECOND) WHERE token_hash=%s', (auth._hash_session_token(token),))
        self.assertIsNone(auth.validate_session_token(token))
        second_token = auth.create_user_session(self.officer_id)
        auth.revoke_session_token(second_token)
        self.assertIsNone(auth.validate_session_token(second_token))

    def test_totp_authentication_is_persistently_rate_limited(self):
        secret = auth.generate_totp_secret()
        self.assertTrue(auth.enable_user_totp(self.officer_id, secret, auth.generate_totp_code(secret))[0])
        self.assertFalse(auth.verify_user_totp(self.officer_id, auth.generate_totp_code(secret))[0])
        with patch.object(auth.time, 'time', return_value=__import__('time').time() + 30):
            self.assertTrue(auth.verify_user_totp(self.officer_id, auth.generate_totp_code(secret))[0])
        for _ in range(5):
            self.assertFalse(auth.verify_user_totp(self.officer_id, 'invalid')[0])
        self.assertFalse(auth.verify_user_totp(self.officer_id, auth.generate_totp_code(secret))[0])

    def test_admin_password_reset_marks_temporary_and_revokes_existing_sessions(self):
        raw = auth.create_user_session(self.officer_id)
        replacement = 'Temporary replacement integration passphrase!'
        ok, message = auth.admin_reset_user_password(self.admin_id, self.officer_name, replacement, replacement)
        self.assertTrue(ok, message)
        self.assertIsNone(auth.validate_session_token(raw))
        ok, identity, message = auth.authenticate_user(self.officer_name, replacement)
        self.assertTrue(ok, message)
        self.assertTrue(identity['must_change_password'])


if __name__ == '__main__':
    unittest.main()
