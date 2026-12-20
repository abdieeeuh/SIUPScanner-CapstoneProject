"""Allocated physical box numbers are always typed manually, never suggested."""

import os
import uuid
import pytest
from streamlit.testing.v1 import AppTest
from modules.archive_session_manager import ArchiveService
from modules import db_manager as db


def test_start_form_is_empty_after_completed_numeric_or_prefixed_box():
    for box in ("00125", "BOKS-09"):
        app = AppTest.from_string(
            """
import streamlit as st
from views.sessions import select_session
class Service:
    def sessions(self,*args,**kwargs):
        return [{'id':1,'box_number':BOX_VALUE,'status':'COMPLETED','default_year':'2015','estimated_document_count':0,'next_file_number':1}]
    def records(self,*args):return []
select_session(Service(),{'id':1})
""".replace("BOX_VALUE", repr(box))
        ).run()
        assert not app.exception
        assert next(field for field in app.text_input if field.label == "Nomor Boks").value == ""


@pytest.mark.skipif(os.getenv("ARSIP_MYSQL_TEST") != "1", reason="Disposable SQL database required")
def test_arbitrary_boxes_keep_leading_zero_and_each_sequence_starts_one():
    assert db.MYSQL_DATABASE == "arsip_test" and db.MYSQL_PORT == 13306
    users = []
    tag = uuid.uuid4().hex[:10]
    with db.get_connection() as c, c.cursor() as q:
        for index in range(2):
            q.execute(
                "INSERT INTO users(username,full_name,password_hash) VALUES(%s,'Petugas Test','unused')",
                ("manual_" + tag + str(index),),
            )
            users.append(q.lastrowid)
        c.commit()
    service = ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None)
    try:
        first = service.start_session(users[0], "0007-" + tag, "2015")
        second = service.start_session(users[1], "0193-" + tag, "2016")
        assert first["box_number"] == "0007-" + tag and second["box_number"] == "0193-" + tag
        assert first["next_file_number"] == second["next_file_number"] == 1
        with pytest.raises(ValueError):
            service.start_session(users[1], first["box_number"], "2015")
    finally:
        with db.get_connection() as c, c.cursor() as q:
            for user in users:
                q.execute("DELETE FROM archive_sessions WHERE assigned_user_id=%s", (user,))
                q.execute("DELETE FROM audit_logs WHERE user_id=%s", (user,))
                q.execute("DELETE FROM users WHERE id=%s", (user,))
            c.commit()


@pytest.mark.skipif(os.getenv("ARSIP_MYSQL_TEST") != "1", reason="Disposable SQL database required")
def test_fresh_box_cannot_use_manual_file_sequence_override():
    assert db.MYSQL_DATABASE == "arsip_test" and db.MYSQL_PORT == 13306
    tag = uuid.uuid4().hex[:12]
    with db.get_connection() as c, c.cursor() as q:
        q.execute(
            "INSERT INTO users(username,full_name,password_hash) VALUES(%s,'Petugas Test','unused')",
            ("first_" + tag,),
        )
        uid = q.lastrowid
        c.commit()
    try:
        with pytest.raises(ValueError, match="1"):
            ArchiveService(session_validator=lambda user, box: None, document_validator=lambda row: None).start_session(uid, "fresh_" + tag, "2015", reconciled_next=7)
    finally:
        with db.get_connection() as c, c.cursor() as q:
            q.execute("DELETE FROM archive_sessions WHERE assigned_user_id=%s", (uid,))
            q.execute("DELETE FROM audit_logs WHERE user_id=%s", (uid,))
            q.execute("DELETE FROM users WHERE id=%s", (uid,))
            c.commit()
