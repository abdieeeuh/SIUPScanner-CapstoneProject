"""Background local inference worker. Run: python -m modules.processing_worker.

Keep this process separate from Streamlit: requests enqueue short SQL work while
one warm local model handles inference without freezing another officer's UI.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import signal
import socket
import threading
import time
import uuid

from modules.processing_queue import ProcessingQueue, record_fingerprint

LOG = logging.getLogger('arsip_vision.worker')


def read_original_pages(record: dict) -> list:
    from modules.storage_manager import STORAGE_ROOT, check_storage_consistency
    from modules.preprocessor import load_document_pages
    root = Path(STORAGE_ROOT).resolve()
    folder = Path(record.get('folder_arsip') or '').resolve()
    if root not in folder.parents or not folder.is_dir() or check_storage_consistency(folder):
        raise ValueError('Original tidak tersedia atau integritas penyimpanan perlu diperiksa.')
    manifest = json.loads((folder / 'metadata.json').read_text(encoding='utf-8'))
    pages = []
    for entry in manifest['documents']:
        path = (folder / entry['filename']).resolve()
        if folder not in path.parents:
            raise ValueError('Lokasi original tidak valid.')
        pages.extend(load_document_pages(path.read_bytes(), path.name))
    return pages


def process_document(record: dict, job: dict) -> tuple[dict, dict, str]:
    from modules.preprocessor import crop_image_margins, deskew_image, preprocess_image, rotate_image
    from modules.ocr_engine import run_ocr_with_metadata
    from modules.extractor import extract_document
    pages = read_original_pages(record)
    options = json.loads(job['options_json'])
    indices = options.get('pages', list(range(len(pages))))
    if any(index >= len(pages) for index in indices):
        raise ValueError('Halaman terpilih tidak tersedia.')
    images = []
    for index in indices:
        image = pages[index]
        if options.get('rotation'):
            image = rotate_image(image, options['rotation'])
        if options.get('deskew'):
            image = deskew_image(image)[0]
        crop = options.get('crop', 0)
        images.append(crop_image_margins(image, crop, crop, crop, crop) if crop else image)
    texts, engines, warnings = [], [], []
    started = time.perf_counter()
    ocr_started = started
    for index, image in enumerate(images):
        try:
            text, engine = run_ocr_with_metadata(preprocess_image(image, mode=job['preprocessing']))
            if text.strip():
                texts.append(f'--- Halaman {index + 1} ---\n{text}')
            engines.append(engine)
        except Exception:
            warnings.append(f'OCR halaman {index + 1} belum berhasil. Anda tetap dapat mengisi data secara manual.')
    ocr_seconds = time.perf_counter() - ocr_started
    text = '\n\n'.join(texts)
    fields, metadata = extract_document(text, mode='ocr')
    metadata = {**metadata, 'warnings': [*warnings, *metadata.get('warnings', [])],
                'ocr_engines': engines, 'preprocessing': job['preprocessing'],
                'ocr_seconds': ocr_seconds, 'processing_seconds': time.perf_counter() - started,
                'queue_job_id': job['id']}
    return fields, metadata, text


class ProcessingWorker:
    def __init__(self, queue=None, processor=None, worker_id=None, record_ids=None):
        self.queue = queue or ProcessingQueue()
        self.processor = processor or process_document
        self.worker_id = worker_id or f'{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}'
        self.stopping = threading.Event()
        self.record_ids = record_ids

    def run_once(self) -> dict | None:
        self.queue.worker_ping(self.worker_id)
        job = self.queue.claim(self.worker_id, self.record_ids)
        if not job:
            return None
        token, job_id = job['lease_token'], job['id']
        record = self.queue.context(job_id, token)
        if record is None:
            return {'job_id': job_id, 'status': 'STALE'}
        if record_fingerprint(record) != job['source_fingerprint']:
            state = self.queue.finish(job_id, token, {}, {'duration_seconds': 0})
            return {'job_id': job_id, 'status': state}
        done = threading.Event()
        lost = threading.Event()
        def heartbeat():
            while not done.wait(min(20, self.queue.lease_seconds / 3)):
                try:
                    self.queue.worker_ping(self.worker_id)
                    if not self.queue.heartbeat(job_id, token):
                        lost.set()
                        return
                except Exception:
                    # Failure to renew never extends the old worker's ownership.
                    LOG.warning('Heartbeat antrean belum berhasil')
        thread = threading.Thread(target=heartbeat, name='processing-lease', daemon=True)
        thread.start()
        try:
            fields, metadata, text = self.processor(record, job)
            state = 'STALE' if lost.is_set() else self.queue.finish(job_id, token, fields, metadata, text)
        except Exception as exc:
            LOG.warning('Pembacaan job gagal (%s)', type(exc).__name__)
            state = self.queue.fail(job_id, token, retryable=False)
        finally:
            done.set()
            thread.join(timeout=1)
        return {'job_id': job_id, 'status': state}

    def run(self, poll_seconds=1.0):
        while not self.stopping.is_set():
            try:
                if self.run_once() is None:
                    self.stopping.wait(poll_seconds)
            except Exception as exc:
                LOG.warning('Worker belum dapat mengakses antrean (%s)', type(exc).__name__)
                self.stopping.wait(max(2, poll_seconds))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true', help='Jalankan paling banyak satu pekerjaan')
    parser.add_argument('--poll-seconds', type=float, default=1)
    args = parser.parse_args()
    if not 0.1 <= args.poll_seconds <= 60:
        parser.error('Poll interval harus 0.1 sampai 60 detik.')
    # Avoid oversubscribing a small CPU with OCR/BLAS/OpenMP thread pools.
    for variable in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
        os.environ.setdefault(variable, os.getenv('PROCESSING_CPU_THREADS', '2'))
    worker = ProcessingWorker()
    def stop(*_):
        worker.stopping.set()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if args.once:
        result = worker.run_once()
        print(json.dumps(result or {'status': 'IDLE'}))
    else:
        worker.run(args.poll_seconds)


if __name__ == '__main__':
    main()
