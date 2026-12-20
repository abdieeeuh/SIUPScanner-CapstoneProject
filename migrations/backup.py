"""Offline operator recovery; never replaces an existing database or originals."""
import argparse
import os
from pathlib import Path
from modules.backup_manager import write_full_backup_zip, restore_from_backup_zip
from scripts.backup_repository import publish_backup, decrypt_backup
from modules.db_manager import get_connection

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description='Hentikan aplikasi sebelum backup/restore. Backup mengandung credential; simpan privat.')
    parser.add_argument('action', choices=['create','restore'])
    parser.add_argument('path', type=Path)
    parser.add_argument('--admin-id', type=int)
    parser.add_argument('--revoke-sessions', action='store_true', help='Cabut semua login untuk maintenance setelah aplikasi dihentikan')
    parser.add_argument('--repository', type=Path, help='Direktori backup terpisah/offsite yang sudah dipasang')
    parser.add_argument('--recipient', help='Fingerprint penuh kunci publik GnuPG untuk enkripsi')
    parser.add_argument('--gpg-home', type=Path, help='Keyring operator, wajib diakses privat')
    parser.add_argument('--keep', type=int, default=7)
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
        write_full_backup_zip(args.path,Path('rekap_arsip.xlsx'),Path('evaluasi_log.csv'),admin_user_id=args.admin_id)
        if args.repository:
            publish_backup(args.path,args.repository,recipient=args.recipient,homedir=args.gpg_home,keep=args.keep)
        elif args.recipient:
            parser.error('--recipient memerlukan --repository; salinan lokal ZIP tetap tersimpan privat.')
        print('Backup lengkap diverifikasi dan tersimpan privat. Periksa tujuan eksternal dan kebijakan retensi.')
    else:
        if args.path.suffix == '.gpg':
            import tempfile
            with tempfile.TemporaryDirectory(prefix='arsip-restore-') as folder:
                source = decrypt_backup(args.path,Path(folder)/'decrypted.zip',homedir=args.gpg_home)
                ok,msg=restore_from_backup_zip(source,Path('rekap_arsip.xlsx'),Path('evaluasi_log.csv'))
        else:
            ok,msg=restore_from_backup_zip(args.path,Path('rekap_arsip.xlsx'),Path('evaluasi_log.csv'))
        print(msg)
        raise SystemExit(0 if ok else 1)
