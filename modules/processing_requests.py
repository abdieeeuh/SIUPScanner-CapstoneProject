"""Durable upload intent; callers already hold the draft's parent-session lock."""
import json


def persist_request(cur, row: dict, user_id: int, preprocessing='normal', options=None):
    from modules.processing_queue import record_fingerprint
    cur.execute('SELECT record_id FROM processing_requests WHERE record_id=%s', (row['id'],))
    if cur.fetchone():
        return
    cur.execute('INSERT INTO processing_requests(record_id,user_id,preprocessing,options_json,source_fingerprint) '
                'VALUES(%s,%s,%s,%s,%s)',
                (row['id'], user_id, preprocessing, json.dumps(options or {}), record_fingerprint(row)))
