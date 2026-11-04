#!/usr/bin/env bash
# Put the previous version back (the code that ran before the last update).
#   sudo /opt/marketing-os/deploy/rollback.sh            code only (the usual case)
#   sudo /opt/marketing-os/deploy/rollback.sh --with-db  also the database copy taken just before the update
#                                                         (changes made since the update are lost)
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
APP_DIR=${APP_DIR:-/opt/marketing-os}
PREV_DIR=${APP_DIR}-previous
BACKUP_DIR=${BACKUP_DIR:-/var/backups/marketing-os}
SERVICE=marketing-os
[[ -d "$PREV_DIR/backend" ]] || { echo "no previous version kept in $PREV_DIR" >&2; exit 1; }
echo "previous version: $(cat "$PREV_DIR/VERSION" 2>/dev/null || echo unknown)   current: $(cat "$APP_DIR/VERSION" 2>/dev/null || echo unknown)"
systemctl stop $SERVICE-worker $SERVICE 2>/dev/null || true
rsync -a --delete --exclude .env --exclude backend/.env --exclude backend/.venv --exclude backend/var --exclude tts-venv \
  --exclude 'backend/marketing.db*' "$PREV_DIR/" "$APP_DIR/"
if [[ "${1:-}" == "--with-db" ]]; then
  f=$(ls -1t "$BACKUP_DIR"/db/marketing-pre-update-*.db.gz 2>/dev/null | head -1)
  [[ -n "$f" ]] || { echo "no pre-update database copy found" >&2; exit 1; }
  db="$APP_DIR/backend/marketing.db"
  cp "$db" "$db.before-rollback-$(date +%Y%m%d-%H%M%S)"
  gunzip -c "$f" > "$db"; rm -f "$db-wal" "$db-shm"
  echo "database restored from $f"
fi
chown -R mos:mos "$APP_DIR"
systemctl start $SERVICE; sleep 5; systemctl start $SERVICE-worker 2>/dev/null || true
curl -fsS http://127.0.0.1:8000/health && echo && echo "rolled back; the site is running." || echo "the app did not answer yet: journalctl -u $SERVICE -n 50"
