"""A consumed authenticator step cannot be reused, even with clock skew."""
from unittest.mock import patch
from tests.test_auth import database
from modules import auth_manager as auth


def test_replayed_counter_rejected_without_update():
    secret = auth.generate_totp_secret()
    now = 1800000000
    row = {'totp_enabled': 1, 'totp_secret': secret, 'totp_last_counter': now // 30}
    with patch.object(auth.time, 'time', return_value=now), database([None, row]) as (cursor, _):
        assert not auth.verify_user_totp(2, auth.generate_totp_code(secret, now))[0]
        assert not any('SET totp_last_counter' in call.args[0] for call in cursor.execute.call_args_list)


def test_new_counter_consumed_under_row_lock():
    secret = auth.generate_totp_secret()
    now = 1800000000
    row = {'totp_enabled': 1, 'totp_secret': secret, 'totp_last_counter': now // 30 - 1}
    with patch.object(auth.time, 'time', return_value=now), database([None, row]) as (cursor, _):
        assert auth.verify_user_totp(2, auth.generate_totp_code(secret, now))[0]
        assert any('FOR UPDATE' in call.args[0] for call in cursor.execute.call_args_list)
        update = next(call for call in cursor.execute.call_args_list if 'SET totp_last_counter' in call.args[0])
        assert update.args[1] == (now // 30, 2)


def test_invalid_secret_and_code_fail_closed():
    assert auth._unused_totp_counter('not base32!!!', '123456', None) is None
    assert auth._unused_totp_counter('not base32!!!', 'abc', None) is None
    secret = auth.generate_totp_secret()
    with patch.object(auth.time, 'time', return_value=1800000000):
        assert auth._unused_totp_counter(secret, auth.generate_totp_code(secret, 1800000000), None) == 60000000
        assert auth._unused_totp_counter(secret, '000000', 60000010) is None


def test_setup_consumes_counter_and_cannot_replace_existing_secret():
    secret = auth.generate_totp_secret()
    with patch.object(auth.time, 'time', return_value=1800000000), database() as (cursor, _):
        cursor.rowcount = 1
        assert auth.enable_user_totp(2, secret, auth.generate_totp_code(secret))[0]
        sql, params = cursor.execute.call_args.args
        assert 'totp_enabled = 0' in sql and params[1] == 60000000
    with database() as (cursor, _):
        cursor.rowcount = 0
        assert not auth.enable_user_totp(2, secret, auth.generate_totp_code(secret))[0]
