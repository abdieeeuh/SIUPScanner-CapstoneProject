"""Queue migrations retain uniqueness and cascade semantics on native MySQL.

Only opt-in, disposable arsip_test on loopback port 13306 is accepted. Randomly
prefixed synthetic tables keep this independent from normal workflow fixtures.
"""

from __future__ import annotations

import os
import re
import uuid

import pytest

from migrations.dispatch import migrate_dispatch
from migrations.processing import migrate_processing
from modules import db_manager as db


pytestmark = pytest.mark.skipif(
    os.getenv("ARSIP_MYSQL_TEST") != "1", reason="Disposable SQL integration disabled"
)

TABLES = (
    "form_submission_jobs",
    "form_dispatch_scheduler",
    "processing_jobs",
    "processing_workers",
    "processing_users",
    "processing_scheduler",
    "arsip_siup",
    "users",
)


class ScopedCursor:
    """Apply the real migration to exclusively owned synthetic table names."""

    def __init__(self, cursor, prefix):
        self.cursor = cursor
        self.prefix = prefix

    def execute(self, statement, args=None):
        statement = re.sub(
            r"\b(" + "|".join(TABLES) + r")\b",
            lambda match: self.prefix + match.group(),
            statement,
        )
        return self.cursor.execute(statement, args)

    def fetchall(self):
        return self.cursor.fetchall()


@pytest.fixture
def queue_tables():
    assert db.MYSQL_HOST in ("127.0.0.1", "localhost")
    assert db.MYSQL_DATABASE == "arsip_test" and db.MYSQL_PORT == 13306
    prefix = "compat_" + uuid.uuid4().hex[:10] + "_"
    with db.get_connection() as connection, connection.cursor() as cursor:
        scoped = ScopedCursor(cursor, prefix)
        scoped.execute("CREATE TABLE users(id INT PRIMARY KEY) ENGINE=InnoDB")
        scoped.execute("CREATE TABLE arsip_siup(id INT PRIMARY KEY) ENGINE=InnoDB")
        try:
            yield connection, scoped
        finally:
            connection.rollback()
            for table in TABLES:
                scoped.execute(f"DROP TABLE IF EXISTS {table}")
            connection.commit()


@pytest.mark.parametrize(
    "migration,table,terminal",
    [
        (migrate_processing, "processing_jobs", "SUCCEEDED"),
        (migrate_dispatch, "form_submission_jobs", "NOT_SENT"),
    ],
    ids=["inference-queue", "form-outbox"],
)
def test_migrations_preserve_active_uniqueness_replay_and_cascade(queue_tables, migration, table, terminal):
    from pymysql import IntegrityError

    connection, cursor = queue_tables
    migration(cursor)
    cursor.execute("INSERT INTO users(id) VALUES(1)")
    cursor.execute("INSERT INTO arsip_siup(id) VALUES(1),(2)")

    def enqueue(record):
        key = str(uuid.uuid4())
        if table == "processing_jobs":
            cursor.execute(
                "INSERT INTO processing_jobs(record_id,user_id,mode,preprocessing,options_json,source_fingerprint) "
                "VALUES(%s,1,'vision','normal','{}',%s)",
                (record, key),
            )
        else:
            cursor.execute(
                "INSERT INTO form_submission_jobs(id,record_id,user_id,transport,payload_hash) "
                "VALUES(%s,%s,1,'browser',%s)",
                (key, record, key),
            )

    enqueue(1)
    with pytest.raises(IntegrityError) as duplicate:
        enqueue(1)
    assert duplicate.value.args[0] == 1062
    cursor.execute(f"UPDATE {table} SET status=%s WHERE record_id=1", (terminal,))
    enqueue(1)
    enqueue(2)
    cursor.execute(f"SELECT id,status,active_record FROM {table} ORDER BY record_id,status")
    before = cursor.fetchall()
    assert len(before) == 3
    assert sum(row["active_record"] is None for row in before) == 1

    migration(cursor)
    cursor.execute(f"SELECT id,status,active_record FROM {table} ORDER BY record_id,status")
    assert cursor.fetchall() == before

    cursor.execute("DELETE FROM arsip_siup WHERE id=1")
    cursor.execute(f"SELECT record_id FROM {table}")
    assert cursor.fetchall() == [{"record_id": 2}]
    cursor.execute("DELETE FROM users WHERE id=1")
    cursor.execute(f"SELECT record_id FROM {table}")
    assert not cursor.fetchall()
    connection.commit()
