"""Runtime boundaries: synthetic queues/processes only, never real services or forms."""

from contextlib import contextmanager
import json
import runpy
import signal
import subprocess
import threading
from unittest.mock import Mock, patch

from PIL import Image
import pytest

from modules import processing_worker as processing
from modules.processing_queue import record_fingerprint
from scripts import run_local


def database(cursor=None):
    cursor = cursor or Mock()
    connection = Mock()
    connection.cursor.return_value.__enter__ = Mock(return_value=cursor)
    connection.cursor.return_value.__exit__ = Mock(return_value=False)

    @contextmanager
    def connect(*args, **kwargs):
        yield connection

    return connect, connection, cursor


def queue_job(record=None):
    record = record or {"id": 1, "google_form_status": "DRAFT"}
    job = {"id": 7, "lease_token": "lease-token", "source_fingerprint": record_fingerprint(record)}
    queue = Mock(lease_seconds=0.006)
    queue.claim.return_value = job
    queue.context.return_value = record
    queue.finish.return_value = "SUCCEEDED"
    return queue, job, record


def test_worker_ignores_missing_context_and_changed_source():
    queue, job, _ = queue_job()
    processor = Mock()
    queue.context.return_value = None
    assert processing.ProcessingWorker(queue, processor, "synthetic").run_once()["status"] == "STALE"
    processor.assert_not_called()
    queue.context.return_value = {"id": 2}
    assert processing.ProcessingWorker(queue, processor, "synthetic").run_once()["status"] == "SUCCEEDED"
    queue.finish.assert_called_once_with(job["id"], job["lease_token"], {}, {"duration_seconds": 0})
    processor.assert_not_called()


def test_worker_lost_lease_drops_late_result_and_redacts_heartbeat_error(caplog):
    queue, _, _ = queue_job()
    heartbeat_finished = threading.Event()
    thread_class = threading.Thread

    def start_heartbeat_thread(target, **kwargs):
        def fenced_target():
            try:
                target()
            finally:
                heartbeat_finished.set()

        return thread_class(target=fenced_target, **kwargs)

    def heartbeat(*args):
        if queue.heartbeat.call_count == 1:
            raise RuntimeError("PRIVATE DOCUMENT FRAGMENT")
        return False

    queue.heartbeat.side_effect = heartbeat

    def processor(record, job):
        # Wait for the real heartbeat target to finish after setting its lost-lease fence.
        assert heartbeat_finished.wait(1)
        return {"uraian_informasi": "PT SYNTHETIC"}, {"duration_seconds": 0.01}, ""

    with patch.object(processing.threading, "Thread", side_effect=start_heartbeat_thread):
        result = processing.ProcessingWorker(queue, processor, "synthetic").run_once()
    assert result["status"] == "STALE"
    queue.finish.assert_not_called()
    queue.fail.assert_not_called()
    assert "Heartbeat antrean belum berhasil" in caplog.text
    assert "PRIVATE DOCUMENT FRAGMENT" not in caplog.text


def test_worker_processor_failure_is_nonretrying_and_redacted(caplog):
    queue, job, _ = queue_job()
    queue.fail.return_value = "FAILED"
    processor = Mock(side_effect=RuntimeError("PRIVATE OCR TEXT"))
    result = processing.ProcessingWorker(queue, processor, "synthetic").run_once()
    assert result == {"job_id": job["id"], "status": "FAILED"}
    queue.fail.assert_called_once_with(job["id"], job["lease_token"], retryable=False)
    assert "RuntimeError" in caplog.text and "PRIVATE OCR TEXT" not in caplog.text


def test_worker_loop_waits_when_idle_and_on_database_failure(caplog):
    queue = Mock()
    worker = processing.ProcessingWorker(queue=queue)
    worker.stopping = Mock()
    worker.stopping.is_set.side_effect = [False, False, True]
    worker.run_once = Mock(side_effect=[None, ConnectionError("PRIVATE DB DETAILS")])
    worker.run(0.25)
    assert [call.args[0] for call in worker.stopping.wait.call_args_list] == [0.25, 2]
    assert "ConnectionError" in caplog.text and "PRIVATE DB DETAILS" not in caplog.text


def test_original_pages_reject_outside_storage_and_manifest_traversal(tmp_path):
    root = tmp_path / "storage"
    root.mkdir()
    with patch("modules.storage_manager.STORAGE_ROOT", root):
        with pytest.raises(ValueError, match="Original"):
            processing.read_original_pages({"folder_arsip": str(tmp_path)})
        folder = root / "draft"
        folder.mkdir()
        (folder / "metadata.json").write_text(json.dumps({"documents": [{"filename": "../outside.png"}]}))
        with (
            patch("modules.storage_manager.check_storage_consistency", return_value=[]),
            patch("modules.preprocessor.load_document_pages") as load,
        ):
            with pytest.raises(ValueError, match="Lokasi"):
                processing.read_original_pages({"folder_arsip": str(folder)})
        load.assert_not_called()


def test_document_processing_reports_missing_page_and_safe_ocr_failure():
    page = Image.new("RGB", (64, 80), "white")
    job = {"id": 5, "mode": "ocr", "options_json": '{"pages":[1]}', "preprocessing": "normal"}
    with patch.object(processing, "read_original_pages", return_value=[page]):
        with pytest.raises(ValueError, match="Halaman"):
            processing.process_document({}, job)
        job = {**job, "options_json": '{"pages":[0],"deskew":true}'}
        with (
            patch("modules.preprocessor.deskew_image", return_value=(page, 0)) as deskew,
            patch("modules.ocr_engine.run_ocr_with_metadata", side_effect=RuntimeError("PRIVATE IMAGE DATA")),
            patch("modules.extractor.extract_document", return_value=({}, {"warnings": ["Manual review"]})),
        ):
            _, metadata, text = processing.process_document({}, job)
    deskew.assert_called_once()
    assert not text and metadata["ocr_engines"] == []
    assert metadata["warnings"][-1] == "Manual review"
    assert "PRIVATE IMAGE DATA" not in str(metadata)
    assert "OCR halaman 1" in metadata["warnings"][0]


@pytest.mark.filterwarnings("ignore:.*found in sys.modules.*:RuntimeWarning")
def test_processing_cli_once_is_idle_without_sql_or_inference(monkeypatch, capsys):
    queue = Mock()
    queue.claim.return_value = None
    handlers = {}
    monkeypatch.setattr("modules.processing_queue.ProcessingQueue", lambda: queue)
    monkeypatch.setattr(signal, "signal", lambda key, callback: handlers.setdefault(key, callback))
    monkeypatch.setattr("sys.argv", ["processing_worker", "--once"])
    monkeypatch.setenv("PROCESSING_CPU_THREADS", "3")
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        monkeypatch.delenv(key, raising=False)
    runpy.run_module("modules.processing_worker", run_name="__main__")
    assert json.loads(capsys.readouterr().out) == {"status": "IDLE"}
    assert set(handlers) == {signal.SIGINT, signal.SIGTERM}
    assert __import__("os").environ["OMP_NUM_THREADS"] == "3"
    queue.context.assert_not_called()


@pytest.mark.filterwarnings("ignore:.*found in sys.modules.*:RuntimeWarning")
def test_processing_cli_signal_stops_poll_loop(monkeypatch):
    handlers = {}
    queue = Mock()
    queue.claim.return_value = None
    queue.worker_ping.side_effect = lambda *_: handlers[signal.SIGTERM]()
    monkeypatch.setattr("modules.processing_queue.ProcessingQueue", lambda: queue)
    monkeypatch.setattr(signal, "signal", lambda key, callback: handlers.setdefault(key, callback))
    monkeypatch.setattr("sys.argv", ["processing_worker", "--poll-seconds", ".1"])
    runpy.run_module("modules.processing_worker", run_name="__main__")
    queue.claim.assert_called_once()


@pytest.mark.parametrize("value", ["0", "61"])
def test_processing_cli_rejects_invalid_poll_interval(monkeypatch, value):
    monkeypatch.setattr("sys.argv", ["processing_worker", "--poll-seconds", value])
    with patch.object(processing, "ProcessingWorker") as worker, pytest.raises(SystemExit) as error:
        processing.main()
    assert error.value.code == 2
    worker.assert_not_called()


@pytest.mark.parametrize("ready", [False, None])
def test_launcher_refuses_unmigrated_database_without_starting_children(monkeypatch, ready):
    connect, _, cursor = database()
    cursor.fetchone.return_value = ready
    monkeypatch.setattr("modules.db_manager.get_connection", connect)
    with (
        patch.object(run_local.subprocess, "Popen") as spawn,
        pytest.raises(SystemExit, match="Database belum siap"),
    ):
        run_local.main()
    spawn.assert_not_called()
    assert "version=4" in cursor.execute.call_args.args[0]


@pytest.mark.parametrize("stop_with_signal", [False, True])
def test_launcher_starts_three_roles_and_reaps_children(tmp_path, monkeypatch, capsys, stop_with_signal):
    connect, _, cursor = database()
    cursor.fetchone.return_value = {"version": 3}
    monkeypatch.setattr("modules.db_manager.get_connection", connect)
    monkeypatch.setattr(run_local, "__file__", str(tmp_path / "scripts" / "run_local.py"))
    handlers = {}
    monkeypatch.setattr(run_local.signal, "signal", lambda key, callback: handlers.setdefault(key, callback))
    children = [Mock() for _ in range(3)]
    for child in children:
        child.poll.return_value = None
    if stop_with_signal:
        monkeypatch.setattr(run_local.time, "sleep", lambda _: handlers[signal.SIGTERM]())
    else:
        children[0].poll.return_value = 0
    children[2].wait.side_effect = subprocess.TimeoutExpired("synthetic child", 5)
    spawn = Mock(side_effect=children)
    monkeypatch.setattr(run_local.subprocess, "Popen", spawn)
    run_local.main()
    commands = [call.args[0] for call in spawn.call_args_list]
    assert [command[2] for command in commands] == [
        "modules.processing_worker",
        "modules.form_worker",
        "streamlit",
    ]
    assert commands[-1][-2:] == ["run", "app.py"]
    for child in children[1:]:
        child.terminate.assert_called_once()
    children[2].kill.assert_called_once()
    if stop_with_signal:
        children[0].terminate.assert_called_once()
    else:
        children[0].terminate.assert_not_called()
    assert "127.0.0.1:8501" in capsys.readouterr().out
    for name in ("processing", "forms", "ui"):
        assert (tmp_path / ".local" / "runlogs" / f"{name}.log").stat().st_mode & 0o777 == 0o600
    assert all(call.kwargs["stdout"].closed for call in spawn.call_args_list)


@pytest.mark.filterwarnings("ignore:.*found in sys.modules.*:RuntimeWarning")
def test_launcher_module_entrypoint_reports_database_failure(monkeypatch):
    monkeypatch.setattr(
        "modules.db_manager.get_connection", Mock(side_effect=ConnectionError("PRIVATE CONNECTION"))
    )
    with pytest.raises(SystemExit) as error:
        runpy.run_module("scripts.run_local", run_name="__main__")
    assert "PRIVATE CONNECTION" not in str(error.value)


def test_form_worker_idle_error_and_interrupt_are_bounded(monkeypatch, caplog):
    worker = Mock()
    worker.run_once.side_effect = [False, RuntimeError("PRIVATE FORM URL"), KeyboardInterrupt()]
    monkeypatch.setattr("modules.form_dispatch.FormDispatch", lambda: worker)
    delays = []
    monkeypatch.setattr("time.sleep", delays.append)
    runpy.run_module("modules.form_worker", run_name="__main__")
    assert delays == [1, 2]
    assert "RuntimeError" in caplog.text and "PRIVATE FORM URL" not in caplog.text


def run_backup(monkeypatch, argv):
    monkeypatch.setattr("sys.argv", ["backup", *argv])
    return runpy.run_module("migrations.backup", run_name="__main__")


def test_backup_cli_requires_maintenance_before_touching_database(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSIP_MAINTENANCE", "false")
    with patch("modules.db_manager.get_connection") as connect, pytest.raises(SystemExit) as error:
        run_backup(monkeypatch, ["create", str(tmp_path / "backup.zip")])
    assert error.value.code == 2
    connect.assert_not_called()


def test_backup_cli_revokes_sessions_and_creates_private_exclusive_file(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSIP_MAINTENANCE", "true")
    connect, connection, cursor = database()
    monkeypatch.setattr("modules.db_manager.get_connection", connect)
    authorize = Mock()
    monkeypatch.setattr("modules.backup_manager._authorize", authorize)
    def synthetic_writer(path, *args, **kwargs):
        import os
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(b"SYNTHETIC BACKUP")
    builder = Mock(side_effect=synthetic_writer)
    monkeypatch.setattr("modules.backup_manager.write_full_backup_zip", builder)
    destination = tmp_path / "private" / "backup.zip"
    run_backup(monkeypatch, ["create", str(destination), "--admin-id", "9", "--revoke-sessions"])
    authorize.assert_called_once_with(cursor, 9)
    cursor.execute.assert_called_once_with("DELETE FROM user_sessions")
    connection.commit.assert_called_once()
    assert destination.read_bytes() == b"SYNTHETIC BACKUP"
    assert destination.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        run_backup(monkeypatch, ["create", str(destination), "--admin-id", "9"])
    assert destination.read_bytes() == b"SYNTHETIC BACKUP"


def test_backup_cli_does_not_revoke_or_create_when_actor_unauthorized(tmp_path, monkeypatch):
    monkeypatch.setenv("ARSIP_MAINTENANCE", "true")
    connect, _, cursor = database()
    monkeypatch.setattr("modules.db_manager.get_connection", connect)
    monkeypatch.setattr(
        "modules.backup_manager._authorize", Mock(side_effect=ValueError("Akses administrator diperlukan"))
    )
    with patch("modules.backup_manager.write_full_backup_zip") as build, pytest.raises(ValueError):
        run_backup(
            monkeypatch, ["create", str(tmp_path / "backup.zip"), "--admin-id", "9", "--revoke-sessions"]
        )
    cursor.execute.assert_not_called()
    build.assert_not_called()
    assert not (tmp_path / "backup.zip").exists()


@pytest.mark.parametrize("ok", [True, False])
def test_backup_cli_restore_exit_code_and_arguments(tmp_path, monkeypatch, capsys, ok):
    monkeypatch.setenv("ARSIP_MAINTENANCE", "true")
    source = tmp_path / "backup.zip"
    source.write_bytes(b"SYNTHETIC ZIP")
    restore = Mock(return_value=(ok, "Synthetic restore result"))
    monkeypatch.setattr("modules.backup_manager.restore_from_backup_zip", restore)
    with patch("modules.db_manager.get_connection") as connect, pytest.raises(SystemExit) as error:
        run_backup(monkeypatch, ["restore", str(source)])
    assert error.value.code == (0 if ok else 1)
    assert restore.call_args.args[0] == source
    connect.assert_not_called()
    assert "Synthetic restore result" in capsys.readouterr().out
