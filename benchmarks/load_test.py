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


def validate_target(host, port, database):
    if (host not in ('127.0.0.1', 'localhost') or int(port) != 13306
            or not database.endswith('_test')):
        raise ValueError('Gunakan instance disposable lokal port 13306 dan database berakhiran _test.')


def load_samples(count=1, manifest=None, document=None):
    import hashlib
    import io
    from PIL import Image, ImageDraw
    if manifest:
        from benchmarks.evaluate import load_research_manifest
        source = Path(manifest)
        data = load_research_manifest(source)
        if len(data['documents']) < count:
            raise ValueError('Dataset memerlukan satu hardfile berbeda untuk setiap pekerjaan.')
        documents = [[(Path(page).name, (source.parent / page).read_bytes()) for page in row['pages']]
                     for row in data['documents'][:count]]
    elif document:
        path = Path(document)
        documents = [[(path.name, path.read_bytes())] for _ in range(count)]
    else:
        documents = []
        for index in range(count):
            image = Image.new('RGB', (320 + index % 5 * 40, 400 + index % 3 * 40), 'white')
            ImageDraw.Draw(image).text((20, 30), f'SYNTHETIC QUEUE FIXTURE {index}', fill='black')
            output = io.BytesIO(); image.save(output, format='PNG'); image.close()
            documents.append([(f'synthetic-{index}.png', output.getvalue())])
    from modules.preprocessor import validate_document
    return [{'documents': pages, 'sha256': hashlib.sha256(b''.join(raw for _, raw in pages)).hexdigest(),
             'page_count': sum(validate_document(raw, name)['page_count'] for name, raw in pages)}
            for pages in documents]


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
                  simulated_seconds=.02, max_seconds=600, *, pattern='burst', jobs_per_client=1,
                  interval_seconds=.1, manifest=None):
    from modules import db_manager as db
    from migrations.processing import migrate_processing
    from modules.archive_session_manager import ArchiveService
    from modules.processing_queue import ProcessingQueue
    from modules.processing_worker import ProcessingWorker, process_document
    from modules.storage_manager import STORAGE_ROOT, save_draft_documents
    validate_target(db.MYSQL_HOST, db.MYSQL_PORT, db.MYSQL_DATABASE)
    if not 1 <= clients <= 100 or not 1 <= workers <= 8 or engine not in ('simulated', 'local'):
        raise ValueError('Parameter load test tidak valid.')
    if (pattern not in ('burst', 'continuous') or type(jobs_per_client) is not int
            or not 1 <= jobs_per_client <= 100 or not 0 <= interval_seconds <= 60):
        raise ValueError('Pola dan jumlah pekerjaan beban tidak valid.')
    if engine == 'local' and document is None and manifest is None:
        raise ValueError('Engine local memerlukan --manifest yang diizinkan atau --document historis.')
    total_jobs = clients * jobs_per_client
    samples = load_samples(total_jobs, manifest, document)
    prefix = 'load_' + uuid.uuid4().hex[:14]
    users, records, folders = [], [], []
    service = ArchiveService(session_validator=lambda user, box: None)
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
            for ordinal in range(jobs_per_client):
                draft_id = str(uuid.uuid4())
                sample = samples[i * jobs_per_client + ordinal]
                saved = save_draft_documents(session['id'], draft_id, sample['documents'])
                folders.append(Path(saved['folder']))
                records.append(service.create_draft(session['id'], user, draft_id, saved['folder'], saved['document_hash']))
        def enqueue(index):
            started = time.perf_counter()
            job = queue.request(records[index]['id'], records[index]['user_id'])
            timings.append(time.perf_counter() - started)
            return job
        began = time.perf_counter()
        processor = simulated if engine == 'simulated' else process_document
        def consume(index):
            worker = ProcessingWorker(queue, processor, worker_id=prefix + '-worker-' + str(index), record_ids=[row['id'] for row in records])
            while not stop.is_set():
                if worker.run_once() is None:
                    stop.wait(.01)
        threads = [threading.Thread(target=consume, args=(i,), daemon=True) for i in range(workers)]
        for thread in threads:
            thread.start()
        def produce(client):
            for ordinal in range(jobs_per_client):
                enqueue(client * jobs_per_client + ordinal)
                if pattern == 'continuous' and ordinal < jobs_per_client - 1:
                    stop.wait(interval_seconds)
        with ThreadPoolExecutor(max_workers=clients) as pool:
            list(pool.map(produce, range(clients)))
        import psutil
        process = psutil.Process()
        resources = {'peak_process_rss_bytes': process.memory_info().rss, 'host_cpu_percent': [],
                     'peak_host_memory_percent': psutil.virtual_memory().percent,
                     'disk_before': psutil.disk_usage(str(STORAGE_ROOT.resolve()))._asdict(),
                     'peak_database_connections': 0}
        states = []
        while time.perf_counter() - began < max_seconds:
            started = time.perf_counter()
            with db.get_connection() as conn, conn.cursor() as cur:
                markers = ','.join(['%s'] * len(users))
                cur.execute('SELECT status,COUNT(*) AS n FROM processing_jobs WHERE user_id IN (' + markers + ') GROUP BY status', tuple(users))
                states = {row['status']: row['n'] for row in cur.fetchall()}
                cur.execute("SHOW STATUS LIKE 'Threads_connected'")
                resources['peak_database_connections'] = max(resources['peak_database_connections'], int(cur.fetchone()['Value']))
            resources['peak_process_rss_bytes'] = max(resources['peak_process_rss_bytes'], process.memory_info().rss)
            resources['host_cpu_percent'].append(psutil.cpu_percent())
            resources['peak_host_memory_percent'] = max(resources['peak_host_memory_percent'], psutil.virtual_memory().percent)
            poll_timings.append(time.perf_counter() - started)
            max_active[0] = max(max_active[0], states.get('RUNNING', 0))
            if sum(states.get(state, 0) for state in ('SUCCEEDED', 'FAILED', 'STALE', 'CANCELLED')) == total_jobs:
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
            cur.execute('SELECT status,record_id,TIMESTAMPDIFF(MICROSECOND,queued_at,started_at)/1000000 AS wait_seconds,'
                        'TIMESTAMPDIFF(MICROSECOND,queued_at,finished_at)/1000000 AS total_seconds '
                        'FROM processing_jobs WHERE user_id IN (' + markers + ')', tuple(users))
            measurements = list(cur.fetchall())
            cur.execute('SELECT extraction_metadata FROM arsip_siup WHERE user_id IN (' + markers + ')', tuple(users))
            qualities = [json.loads(row['extraction_metadata'] or '{}').get('extraction_quality') for row in cur.fetchall()]
        completed = sum(row['status'] == 'SUCCEEDED' for row in measurements)
        return {'measured_at': datetime.now(timezone.utc).isoformat(), 'engine': engine,
                'interpretation': 'SQL queue/backpressure measurements only; inference is simulated' if engine == 'simulated' else 'Actual approved document via local OCR/Gemma',
                'clients': clients, 'worker_limit': workers, 'max_observed_running': max_active[0],
                'pattern': pattern, 'jobs_per_client': jobs_per_client, 'requested_jobs': total_jobs,
                'distinct_documents': len({sample['sha256'] for sample in samples}),
                'representative_capacity_claim': False,
                'failed_jobs': sum(row['status'] != 'SUCCEEDED' for row in measurements),
                'unfinished_jobs': total_jobs - len([row for row in measurements if row['status'] in ('SUCCEEDED','FAILED','STALE','CANCELLED')]),
                'incomplete_extraction': sum(q != 'COMPLETE' for q in qualities),
                'worker_recovery': 'NOT_EXERCISED; separate lease-recovery integration tests required',
                'resources': {**resources, 'scope': 'host CPU/memory; Python process RSS excludes external Ollama RSS',
                              'disk_after': psutil.disk_usage(str(STORAGE_ROOT.resolve()))._asdict()},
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
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--pattern', choices=['burst','continuous'], default='burst')
    parser.add_argument('--jobs-per-client', type=int, default=1)
    parser.add_argument('--interval-seconds', type=float, default=.1)
    parser.add_argument('--max-seconds', type=int, default=600)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = run_load_test(args.clients, args.workers, args.engine, args.document, max_seconds=args.max_seconds,
                          manifest=args.manifest, pattern=args.pattern, jobs_per_client=args.jobs_per_client,
                          interval_seconds=args.interval_seconds)
    args.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
