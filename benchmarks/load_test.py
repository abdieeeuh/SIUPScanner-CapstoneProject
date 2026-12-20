"""Measure 30 clients against the real persistent SQL queue.

Default engine=simulated explicitly measures queue/DB scheduling, NOT AI throughput.
Use --engine local --document PATH for actual approved local Gemma/OCR processing.
Requires a disposable, migrated local *_test database; never submits Google Forms.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import threading
import time
import uuid


def percentiles(values):
    ordered = sorted(values)
    def value(percent):
        if not ordered:
            return None
        position = (len(ordered) - 1) * percent
        lower = int(position)
        fraction = position - lower
        return ordered[lower] + (ordered[min(lower + 1, len(ordered) - 1)] - ordered[lower]) * fraction
    return {'p50_seconds': value(.5), 'p95_seconds': value(.95), 'p99_seconds': value(.99)}


def run_load_test(clients=30, workers=1, engine='simulated', document=None,
                  simulated_seconds=.02, max_seconds=600):
    from modules import db_manager as db
    from migrations.processing import migrate_processing
    from modules.archive_session_manager import ArchiveService
    from modules.processing_queue import ProcessingQueue
    from modules.processing_worker import ProcessingWorker, process_document
    from modules.storage_manager import STORAGE_ROOT, save_draft_documents
    if not db.MYSQL_DATABASE.endswith('_test') or db.MYSQL_HOST not in ('127.0.0.1', 'localhost'):
        raise ValueError('Gunakan database lokal disposable dengan nama berakhiran _test.')
    if not 1 <= clients <= 100 or not 1 <= workers <= 8 or engine not in ('simulated', 'local'):
        raise ValueError('Parameter load test tidak valid.')
    if engine == 'local' and document is None:
        raise ValueError('Engine local memerlukan --document yang diizinkan.')
    prefix = 'load_' + uuid.uuid4().hex[:14]
    users, records, folders = [], [], []
    service = ArchiveService()
    queue = ProcessingQueue(max_running=workers, max_pending=max(120, clients), max_per_user=4)
    timings, poll_timings, max_active = [], [], [0]
    stop = threading.Event()
    threads = []
    def simulated(record, job):
        time.sleep(simulated_seconds)
        return {'uraian_informasi': 'PT SYNTHETIC LOAD TEST', 'alamat': 'Jl. Synthetic Load Test'}, {
            'method': 'SIMULATED_LOAD_TEST', 'duration_seconds': simulated_seconds,
            'original_ai_output': [], 'benchmark_only': True}, ''
    try:
        with db.get_connection() as conn, conn.cursor() as cur:
            migrate_processing(cur)
            cur.execute("SELECT COUNT(*) AS pending FROM processing_jobs WHERE status IN ('QUEUED','RUNNING')")
            if cur.fetchone()['pending']:
                raise ValueError('Load test memerlukan antrean test kosong; jangan jalankan bersama suite/worker lain.')
            for i in range(clients):
                cur.execute("INSERT INTO users(username,full_name,password_hash) VALUES(%s,'Synthetic load test','unused')", (prefix + str(i),))
                users.append(cur.lastrowid)
            conn.commit()
        for i, user in enumerate(users):
            session = service.start_session(user, prefix + str(i), '2015')
            draft_id = str(uuid.uuid4())
            folder, digest = '', ''
            if engine == 'local':
                source = Path(document)
                from modules.preprocessor import validate_document
                raw = source.read_bytes()
                validate_document(raw, source.name)
                saved = save_draft_documents(session['id'], draft_id, [(source.name, raw)])
                folder, digest = saved['folder'], saved['document_hash']
                folders.append(Path(folder))
            records.append(service.create_draft(session['id'], user, draft_id, folder, digest))
        def enqueue(index):
            started = time.perf_counter()
            job = queue.enqueue(records[index]['id'], users[index])
            timings.append(time.perf_counter() - started)
            return job
        began = time.perf_counter()
        with ThreadPoolExecutor(max_workers=clients) as pool:
            list(pool.map(enqueue, range(clients)))
        processor = simulated if engine == 'simulated' else process_document
        def consume(index):
            worker = ProcessingWorker(queue, processor, worker_id=prefix + '-worker-' + str(index), record_ids=[row['id'] for row in records])
            while not stop.is_set():
                if worker.run_once() is None:
                    stop.wait(.01)
        threads = [threading.Thread(target=consume, args=(i,), daemon=True) for i in range(workers)]
        for thread in threads:
            thread.start()
        states = []
        while time.perf_counter() - began < max_seconds:
            started = time.perf_counter()
            with db.get_connection() as conn, conn.cursor() as cur:
                markers = ','.join(['%s'] * len(users))
                cur.execute('SELECT status,COUNT(*) AS n FROM processing_jobs WHERE user_id IN (' + markers + ') GROUP BY status', tuple(users))
                states = {row['status']: row['n'] for row in cur.fetchall()}
            poll_timings.append(time.perf_counter() - started)
            max_active[0] = max(max_active[0], states.get('RUNNING', 0))
            if sum(states.get(state, 0) for state in ('SUCCEEDED', 'FAILED', 'STALE', 'CANCELLED')) == clients:
                break
            stop.wait(.01)
        stop.set()
        for thread in threads:
            thread.join(timeout=5)
        if any(thread.is_alive() for thread in threads):
            raise RuntimeError('Worker test masih aktif. Jangan menghapus fixture; hentikan worker dan periksa database test.')
        elapsed = time.perf_counter() - began
        with db.get_connection() as conn, conn.cursor() as cur:
            markers = ','.join(['%s'] * len(users))
            cur.execute('SELECT status,TIMESTAMPDIFF(MICROSECOND,queued_at,started_at)/1000000 AS wait_seconds,'
                        'TIMESTAMPDIFF(MICROSECOND,queued_at,finished_at)/1000000 AS total_seconds '
                        'FROM processing_jobs WHERE user_id IN (' + markers + ')', tuple(users))
            measurements = list(cur.fetchall())
        completed = sum(row['status'] == 'SUCCEEDED' for row in measurements)
        return {'measured_at': datetime.now(timezone.utc).isoformat(), 'engine': engine,
                'interpretation': 'SQL queue/backpressure measurements only; inference is simulated' if engine == 'simulated' else 'Actual approved document via local OCR/Gemma',
                'clients': clients, 'worker_limit': workers, 'max_observed_running': max_active[0],
                'elapsed_seconds': elapsed, 'successful_jobs': completed, 'states': states,
                'throughput_jobs_per_second': completed / elapsed,
                'enqueue': percentiles(timings), 'status_poll_query': percentiles(poll_timings),
                'queue_wait': percentiles([float(row['wait_seconds']) for row in measurements if row['wait_seconds'] is not None]),
                'end_to_end': percentiles([float(row['total_seconds']) for row in measurements if row['total_seconds'] is not None]),
                'google_form_submissions': 0}
    finally:
        stop.set()
        live_workers = any(thread.is_alive() for thread in threads)
        if users and not live_workers:
            with db.get_connection() as conn, conn.cursor() as cur:
                markers = ','.join(['%s'] * len(users))
                for table, column in (('processing_jobs','user_id'), ('processing_users','user_id'), ('audit_logs','user_id'),
                                      ('arsip_siup','user_id'), ('archive_sessions','assigned_user_id'), ('users','id')):
                    cur.execute(f'DELETE FROM `{table}` WHERE `{column}` IN ({markers})', tuple(users))
                conn.commit()
        for folder in ([] if live_workers else folders):
            if STORAGE_ROOT.resolve() in folder.resolve().parents and folder.name in {r['draft_id'] for r in records}:
                shutil.rmtree(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clients', type=int, default=30)
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--engine', choices=['simulated', 'local'], default='simulated')
    parser.add_argument('--document', type=Path)
    parser.add_argument('--max-seconds', type=int, default=600)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = run_load_test(args.clients, args.workers, args.engine, args.document, max_seconds=args.max_seconds)
    args.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
