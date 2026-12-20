#!/bin/bash
set -euo pipefail
umask 077
ARSIP_BACKUP_DIR=/var/backups/arsip-vision/database
install -d -m 0700 "$ARSIP_BACKUP_DIR"
ARSIP_FREE_KB=$(df -Pk "$ARSIP_BACKUP_DIR" | awk 'NR==2 { print $4 }')
if [ "$ARSIP_FREE_KB" -lt 524288 ]; then
    echo "Backup database ditahan: ruang bebas kurang dari 512 MiB." >&2
    exit 1
fi
ARSIP_BACKUP_FILE="$ARSIP_BACKUP_DIR/arsip_vision-$(date -u +%Y%m%dT%H%M%S).sql.gz"
ARSIP_BACKUP_TEMP=$(mktemp "$ARSIP_BACKUP_DIR/.backup-XXXXXX")
trap 'rm -f "$ARSIP_BACKUP_TEMP"' EXIT
/opt/arsip-mysql/bin/mysqldump --defaults-extra-file=/var/backups/arsip-vision/private/mysql-admin.cnf --single-transaction --quick --no-tablespaces --set-gtid-purged=OFF --routines --events --triggers arsip_vision | gzip -c > "$ARSIP_BACKUP_TEMP"
gzip -t "$ARSIP_BACKUP_TEMP"
mv "$ARSIP_BACKUP_TEMP" "$ARSIP_BACKUP_FILE"
