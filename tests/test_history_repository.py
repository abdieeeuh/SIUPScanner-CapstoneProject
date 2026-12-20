"""SQL history tests use scripted cursors, never the operational database."""
from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from modules import history_repository as repo


def database(actor=None, total=2, rows=None):
    connection, cursor = MagicMock(), MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    cursor.fetchone.side_effect = [actor, {'total': total}]
    cursor.fetchall.return_value = rows or []
    ctx = MagicMock()
    ctx.__enter__.return_value = connection
    return patch.object(repo, 'get_connection', return_value=ctx), cursor


def test_fresh_user_scope_filters_pagination_and_selective_columns():
    db, cur = database({'id': 7, 'role': 'petugas'}, rows=[{'id': 1}])
    filters = {'nomor_boks': '00125', 'tahun': '2015', 'petugas': 'Petugas', 'keyword': "a%'_!",
               'start': date(2026, 1, 1), 'end': date(2026, 1, 2)}
    with db:
        result = repo.query_archive_history(7, filters, page=2, page_size=20)
    assert result['total'] == 2 and result['records'] == [{'id': 1}]
    sql, params = cur.execute.call_args.args
    assert 'SELECT *' not in sql and 'original_ai_output' not in sql
    assert 'user_id=%s' in sql and 'LIMIT %s OFFSET %s' in sql
    assert '00125' in params and params[-2:] == (20, 20)
    assert "%a!%'!_!!%" in params and date(2026, 1, 3) in params
    assert "a%'_!" not in sql


@pytest.mark.parametrize('scope', repo.SCOPES)
def test_all_status_scopes_are_server_filtered(scope):
    db, cur = database({'id': 1, 'role': 'admin'})
    with db:
        repo.query_archive_history(1, {'scope': scope})
    assert 'user_id=%s' not in cur.execute.call_args.args[0]


@pytest.mark.parametrize('filters', [{'scope': 'invalid'}, {'nomor_boks': 12}, {'keyword': 'x'*201},
                                    {'start': date(2026, 2, 2)}, {'start': date(2026, 2, 2), 'end': date(2026, 1, 1)}])
def test_invalid_filters_fail_before_record_query(filters):
    db, cur = database({'id': 7, 'role': 'petugas'})
    with db, pytest.raises(ValueError):
        repo.query_archive_history(7, filters)
    assert cur.execute.call_count == 1


@pytest.mark.parametrize('page,size', [(0, 20), (1, 201), (True, 20)])
def test_invalid_page_does_not_connect(page, size):
    with patch.object(repo, 'get_connection') as connection, pytest.raises(ValueError):
        repo.query_archive_history(7, page=page, page_size=size)
    connection.assert_not_called()


def test_revoked_account_cannot_read_or_export():
    db, _ = database()
    with db, pytest.raises(PermissionError):
        list(repo.export_history_records(7))


@pytest.mark.parametrize('role', ['admin', 'petugas'])
def test_selected_detail_is_scoped(role):
    db, cur = database({'id': 7, 'role': role})
    cur.fetchone.side_effect = [{'id': 7, 'role': role}, {'id': 1}]
    with db:
        assert repo.get_history_detail(7, 1) == {'id': 1}
    assert 'original_ai_output' in cur.execute.call_args.args[0]
    assert cur.execute.call_args.args[1] == ((1,) if role == 'admin' else (1, 7))


def test_missing_detail_denied_and_complete_export_fetches_pages():
    db, cur = database({'id': 7, 'role': 'petugas'})
    cur.fetchone.side_effect = [{'id': 7, 'role': 'petugas'}, None]
    with db, pytest.raises(PermissionError):
        repo.get_history_detail(7, 10)
    db, cur = database({'id': 7, 'role': 'petugas'})
    cur.fetchall.side_effect = [[{'id': num} for num in range(201, 1, -1)], [{'id': 1}]]
    with db:
        assert len(list(repo.export_history_records(7))) == 201
    calls = [call for call in cur.execute.call_args_list if 'FROM arsip_siup' in call.args[0]]
    assert len(calls) == 2 and 'id < %s' in calls[-1].args[0]
    assert calls[-1].args[1][-2:] == (2, 200)
    assert any('WITH CONSISTENT SNAPSHOT' in call.args[0] for call in cur.execute.call_args_list)
