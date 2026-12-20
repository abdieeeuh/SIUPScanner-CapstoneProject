import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch
from modules.backup_manager import restore_from_backup_zip


def payload(names):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, value in names.items():
            z.writestr(name, value)
    return buf.getvalue()


def test_traversal_rejected_before_database(tmp_path):
    raw = payload(
        {
            "backup_manifest.json": json.dumps({"schema_version": 2}),
            "db_dump.json": "{}",
            "storage_arsip/../../outside": "bad",
        }
    )
    with patch("modules.backup_manager.get_connection", side_effect=AssertionError("DB accessed")):
        ok, msg = restore_from_backup_zip(raw, Path("x"), Path("y"), tmp_path)
    assert not ok
    assert "path" in msg.lower() or "jalur" in msg.lower()
    assert not (tmp_path.parent / "outside").exists()


def test_replace_forbidden():
    ok, msg = restore_from_backup_zip(payload({}), Path("x"), Path("y"), mode="replace")
    assert not ok
    assert "replace" in msg.lower() or "destruktif" in msg.lower()


def test_partial_restore_file_write_is_removed_and_database_rolled_back(tmp_path):
    import hashlib
    import os
    from modules.backup_manager import TABLES

    members = {
        "db_dump.json": json.dumps({name: [] for name in TABLES}).encode(),
        "storage_arsip/first.png": b"first exact original",
        "storage_arsip/second.png": b"second exact original",
    }
    members["backup_manifest.json"] = json.dumps(
        {
            "schema_version": 4,
            "checksums": {name: hashlib.sha256(raw).hexdigest() for name, raw in members.items()},
        }
    ).encode()

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, *args):
            pass

        def fetchone(self):
            return {"n": 0}

        def fetchall(self):
            return []

    class Connection:
        rolled_back = False
        committed = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def cursor(self):
            return Cursor()

        def rollback(self):
            self.rolled_back = True

        def commit(self):
            self.committed = True

    conn = Connection()
    fdopen = os.fdopen
    calls = []

    class FailingStream:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def write(self, raw):
            self.stream.write(raw[:3])
            self.stream.flush()
            raise OSError("synthetic write failure")

    def write_stream(fd, *args, **kwargs):
        stream = fdopen(fd, *args, **kwargs)
        calls.append(fd)
        return FailingStream(stream) if len(calls) == 2 else stream

    root = tmp_path / "restored"
    with (
        patch("modules.backup_manager.get_connection", return_value=conn),
        patch("modules.backup_manager.os.fdopen", side_effect=write_stream),
    ):
        ok, _ = restore_from_backup_zip(payload(members), tmp_path / "out.xlsx", tmp_path / "out.csv", root)
    assert not ok and conn.rolled_back and not conn.committed
    assert not list(root.rglob("*.png"))
