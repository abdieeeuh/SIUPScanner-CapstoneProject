"""Source-only maintenance backup job; operator must stop all application writers first."""
import os
from pathlib import Path
import tempfile
from modules.backup_manager import write_full_backup_zip
from modules.storage_manager import STORAGE_ROOT
from scripts.backup_repository import publish_backup, disk_capacity


def main():
    if os.getenv('ARSIP_MAINTENANCE', '').lower() != 'true':
        raise ValueError('Jadwal backup memerlukan maintenance dan seluruh penulis dihentikan.')
    destination = Path(os.environ['BACKUP_REPOSITORY'])
    staging = Path(os.environ.get('BACKUP_STAGING', '/var/backups/arsip-vision/full'))
    recipient = os.environ['BACKUP_GPG_RECIPIENT']  # Scheduled copies must be encrypted.
    if not recipient:
        raise ValueError('Fingerprint enkripsi backup wajib dikonfigurasi.')
    disk_capacity(staging)
    with tempfile.TemporaryDirectory(prefix='.full-', dir=staging) as folder:
        source = write_full_backup_zip(Path(folder)/'snapshot.zip', Path('rekap_arsip.xlsx'),
                                       Path('evaluasi_log.csv'), STORAGE_ROOT,
                                       admin_user_id=int(os.environ['BACKUP_ADMIN_ID']))
        publish_backup(source, destination, recipient=recipient,
                       homedir=os.environ.get('BACKUP_GPG_HOME'),
                       keep=int(os.environ.get('BACKUP_KEEP', '7')))
    print('Backup lengkap terenkripsi telah diverifikasi. Periksa monitoring tujuan penyimpanan.')


if __name__ == '__main__':
    main()
