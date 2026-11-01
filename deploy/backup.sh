#!/usr/bin/env bash
# Marketing OS backup: a consistent copy of the database every day (kept 14 days), the settings, and
# the media/designs/videos folder once a week (kept 2 weeks).
# Usage: backup.sh daily | pre-update
# Restore: see docs/deploy-oracle-ar.md ("الاستعادة").
set -Eeuo pipefail

APP_DIR=${APP_DIR:-/opt/marketing-os}
BACKUP_DIR=${BACKUP_DIR:-/var/backups/marketing-os}
DB="$APP_DIR/backend/marketing.db"
STORAGE="$APP_DIR/backend/var/storage"
KIND="${1:-daily}"
STAMP=$(date +%Y%m%d-%H%M%S)

mkdir -p "$BACKUP_DIR/db" "$BACKUP_DIR/storage" "$BACKUP_DIR/env"
chmod 700 "$BACKUP_DIR"

if [[ -f "$DB" ]]; then
  # sqlite's online backup is consistent even while the app is writing (WAL)
  sqlite3 "$DB" ".backup '$BACKUP_DIR/db/marketing-$KIND-$STAMP.db'"
  sqlite3 "$BACKUP_DIR/db/marketing-$KIND-$STAMP.db" 'PRAGMA integrity_check;' | grep -qx ok
  gzip -f "$BACKUP_DIR/db/marketing-$KIND-$STAMP.db"
fi
[[ -f "$APP_DIR/.env" ]] && install -m 600 "$APP_DIR/.env" "$BACKUP_DIR/env/env-$STAMP"

# media, designs and videos: weekly (Sunday) and before every update
if [[ "$KIND" == "pre-update" || "$(date +%u)" == "7" ]] && [[ -d "$STORAGE" ]]; then
  tar -czf "$BACKUP_DIR/storage/storage-$KIND-$STAMP.tar.gz" -C "$APP_DIR/backend/var" storage
fi

find "$BACKUP_DIR/db" -name 'marketing-*.db.gz' -mtime +14 -delete
find "$BACKUP_DIR/env" -name 'env-*' -mtime +14 -delete
find "$BACKUP_DIR/storage" -name 'storage-*.tar.gz' -mtime +14 -delete
echo "backup ($KIND) done: $BACKUP_DIR"
