"""Background local inference worker. Run: python -m modules.processing_worker.

Keep this process separate from Streamlit: requests enqueue short SQL work while
one warm local model handles inference without freezing another officer's UI.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from itertools import groupby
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


MAX_HARDFILE_PAGES = 100
MAX_HARDFILE_BYTES = 100 * 1024 * 1024
MAX_OCR_CHARS = 200_000


class _OriginalPages:
    """A page index contains paths, never decoded rasters or entire PDFs."""
    def __init__(self, entries):
        self.entries = tuple(entries)

    def __len__(self):
        return len(self.entries)

    def __getitem__(self, index):
        from modules.preprocessor import iter_document_pages
        path, page_index = self.entries[index]
        pages = iter_document_pages(path.read_bytes(), path.name, [page_index])
        try:
            return next(pages)
        finally:
            pages.close()


    def selected(self, indices):
        """Stream consecutive pages of each source through one decoder context."""
        from modules.preprocessor import iter_document_pages
        indexed = ((index, self.entries[index]) for index in indices)
        for path, group in groupby(indexed, key=lambda item: item[1][0]):
            members = list(group)
            selected = [entry[1][1] for entry in members]
            with closing(iter_document_pages(path.read_bytes(), path.name, selected)) as pages:
                for (index, _), image in zip(members, pages):
                    yield index, image


def read_original_pages(record: dict):
    """Validate originals then return lazy indexed pages, preserving list-like use."""
    from modules.storage_manager import STORAGE_ROOT, check_storage_consistency
    from modules.preprocessor import validate_document
    root = Path(STORAGE_ROOT).resolve()
    folder = Path(record.get('folder_arsip') or '').resolve()
    if root not in folder.parents or not folder.is_dir() or check_storage_consistency(
        folder, draft_id=record.get('draft_id'), session_id=record.get('archive_session_id'),
        document_hash=record.get('file_sha256')
    ):
        raise ValueError('Original tidak tersedia atau integritas penyimpanan perlu diperiksa.')
    manifest = json.loads((folder / 'metadata.json').read_text(encoding='utf-8'))
    entries, total_bytes = [], 0
    for entry in manifest['documents']:
        path = (folder / entry['filename']).resolve()
        if folder not in path.parents:
            raise ValueError('Lokasi original tidak valid.')
        total_bytes += path.stat().st_size
        if total_bytes > MAX_HARDFILE_BYTES:
            raise ValueError('Total ukuran original hardfile melebihi batas 100 MB.')
        info = validate_document(path.read_bytes(), path.name)
        if len(entries) + info['page_count'] > MAX_HARDFILE_PAGES:
            raise ValueError('Jumlah halaman hardfile melebihi batas 100 halaman.')
        entries.extend((path, index) for index in range(info['page_count']))
    return _OriginalPages(entries)


def _transform_page(image, options):
    from modules.preprocessor import crop_image_margins, deskew_image, rotate_image
    current = image
    if options.get('rotation'):
        current = rotate_image(current, options['rotation'])
    if options.get('deskew'):
        current = deskew_image(current)[0]
    crop = options.get('crop', 0)
    if crop:
        current = crop_image_margins(current, crop, crop, crop, crop)
    return current


def process_document(record: dict, job: dict) -> tuple[dict, dict, str]:
    from modules.preprocessor import prepare_ocr_image
    from modules.ocr_engine import run_ocr_with_metadata
    from modules.extractor import extract_document
    started = time.perf_counter()
    pages = read_original_pages(record)
    options = json.loads(job['options_json'])
    indices = options.get('pages', list(range(len(pages))))
    if not indices or len(set(indices)) != len(indices) or any(
        type(index) is not int or not 0 <= index < len(pages) for index in indices
    ):
        raise ValueError('Halaman terpilih tidak tersedia.')
    texts, engines, warnings, preprocessing = [], [], [], []
    ocr_seconds, preprocessing_seconds, text_chars = 0.0, 0.0, 0
    selected_pages = (pages.selected(indices) if isinstance(pages, _OriginalPages)
                      else ((index, pages[index]) for index in indices))
    with closing(selected_pages):
        for ordinal, (index, image) in enumerate(selected_pages, 1):
            transformed = _transform_page(image, options)
            stage = time.perf_counter()
            processed, preparation = prepare_ocr_image(transformed, job['preprocessing'])
            preprocessing_seconds += time.perf_counter() - stage
            preprocessing.append({**preparation, 'source_page': index + 1})
            ocr_started = time.perf_counter()
            try:
                text, engine = run_ocr_with_metadata(processed)
                if text.strip():
                    text_chars += len(text)
                    if text_chars > MAX_OCR_CHARS:
                        raise ValueError('Teks hardfile melebihi batas aman; pecah pekerjaan atau isi manual.')
                    texts.append(f'--- Halaman {ordinal} (original {index + 1}) ---\n{text}')
                engines.append(engine)
            except ValueError:
                raise
            except Exception:
                warnings.append(f'OCR halaman {ordinal} belum berhasil. Anda tetap dapat mengisi data secara manual.')
            finally:
                ocr_seconds += time.perf_counter() - ocr_started
                processed.close()
                if transformed is not image:
                    transformed.close()
                if isinstance(pages, _OriginalPages):
                    image.close()
    text = '\n\n'.join(texts)
    inference_started = time.perf_counter()
    fields, metadata = extract_document(text, mode='ocr')
    metadata = {**metadata, 'warnings': [*warnings, *metadata.get('warnings', [])],
                'ocr_engines': engines, 'preprocessing': job['preprocessing'],
                'page_preprocessing': preprocessing, 'page_count': len(indices),
                'preprocessing_seconds': preprocessing_seconds, 'ocr_seconds': ocr_seconds,
                'inference_seconds': time.perf_counter() - inference_started,
                'processing_seconds': time.perf_counter() - started, 'queue_job_id': job['id']}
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
