"""Start the existing UI and both bounded workers with the same private .env.

Run from project root: .venv/bin/python -m scripts.run_local
Configure MySQL and run the explicit backed-up migration first.
"""
from __future__ import annotations
import logging
from pathlib import Path
import signal
import subprocess
import sys
import time
from dotenv import load_dotenv


def main():
    root=Path(__file__).resolve().parents[1]
    load_dotenv(root/'.env',override=False)
    from modules.db_manager import get_connection
    try:
        with get_connection() as conn,conn.cursor() as cur:
            cur.execute('SELECT version FROM schema_migrations WHERE version=3')
            if not cur.fetchone():raise RuntimeError
    except Exception:
        raise SystemExit('Database belum siap. Isi kredensial MySQL privat dan jalankan python -m migrations.migrate terlebih dahulu.')
    logs=root/'.local'/'runlogs';logs.mkdir(parents=True,exist_ok=True,mode=0o700)
    children=[];streams=[];stopping=False
    def stop(*_):
        nonlocal stopping
        stopping=True
    signal.signal(signal.SIGINT,stop);signal.signal(signal.SIGTERM,stop)
    try:
        for name,args in [('processing',['-m','modules.processing_worker']),('forms',['-m','modules.form_worker']),('ui',['-m','streamlit','run','app.py'])]:
            stream=(logs/(name+'.log')).open('a',encoding='utf-8');streams.append(stream)
            (logs/(name+'.log')).chmod(0o600)
            children.append(subprocess.Popen([sys.executable,*args],cwd=root,stdout=stream,stderr=subprocess.STDOUT))
        print('Arsip Vision: http://127.0.0.1:8501 — UI, worker AI, dan worker Google Form aktif.',flush=True)
        while not stopping:
            if any(child.poll() is not None for child in children):
                logging.error('Salah satu proses berhenti; periksa log lokal administrator.')
                break
            time.sleep(.5)
    finally:
        for child in children:
            if child.poll() is None:child.terminate()
        for child in children:
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill()
        for stream in streams:stream.close()
        # Abrupt inference is safe to retry under its lease. Form sends are left
        # RUNNING and later become UNCERTAIN; external submissions are never replayed.


if __name__=='__main__':main()
