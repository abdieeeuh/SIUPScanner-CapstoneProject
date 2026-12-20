"""Offline operator recovery; never replaces an existing database or originals."""
import argparse
import os
from pathlib import Path
from modules.backup_manager import build_full_backup_zip, restore_from_backup_zip
from modules.db_manager import get_connection

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description='Hentikan aplikasi sebelum backup/restore. Backup mengandung credential; simpan privat.')
    parser.add_argument('action', choices=['create','restore'])
    parser.add_argument('path', type=Path)
    parser.add_argument('--admin-id', type=int)
    parser.add_argument('--revoke-sessions', action='store_true', help='Cabut semua login untuk maintenance setelah aplikasi dihentikan')
    args=parser.parse_args()
    if os.getenv('ARSIP_MAINTENANCE','').lower()!='true':
        parser.error('Hentikan aplikasi, lalu gunakan ARSIP_MAINTENANCE=true.')
    if args.action=='create':
        if args.revoke_sessions:
            with get_connection() as conn, conn.cursor() as cur:
                from modules.backup_manager import _authorize
                _authorize(cur,args.admin_id)
                cur.execute('DELETE FROM user_sessions')
                conn.commit()
        raw=build_full_backup_zip(Path('rekap_arsip.xlsx'),Path('evaluasi_log.csv'),admin_user_id=args.admin_id)
        args.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd=os.open(args.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as stream: stream.write(raw)
        print('Backup lengkap tersimpan privat. Simpan pada media terenkripsi sesuai kebijakan instansi.')
    else:
        ok,msg=restore_from_backup_zip(args.path.read_bytes(),Path('rekap_arsip.xlsx'),Path('evaluasi_log.csv'))
        print(msg)
        raise SystemExit(0 if ok else 1)
