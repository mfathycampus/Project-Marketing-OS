#!/usr/bin/env bash
# Restore the database (and optionally media) from a backup. Run on the server:
#   sudo /opt/marketing-os/deploy/restore.sh latest                 # newest local daily copy
#   sudo /opt/marketing-os/deploy/restore.sh offsite-latest         # newest off-site copy (needs backup.env)
#   sudo /opt/marketing-os/deploy/restore.sh /path/marketing-....db.gz[.gpg]
#   add --with-media to also restore the newest media archive from the same place
# The current database is kept as marketing.db.before-restore-<time>.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
APP_DIR=${APP_DIR:-/opt/marketing-os}
BACKUP_DIR=${BACKUP_DIR:-/var/backups/marketing-os}
BACKUP_ENV=${BACKUP_ENV:-/etc/marketing-os/backup.env}
SERVICE=marketing-os
SRC="${1:?usage: restore.sh latest|offsite-latest|<file> [--with-media]}"
MEDIA=0; [[ "${2:-}" == "--with-media" ]] && MEDIA=1
OFFSITE_REMOTE="" BACKUP_PASSPHRASE=""
# shellcheck disable=SC1090
[[ -f "$BACKUP_ENV" ]] && . "$BACKUP_ENV"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT

newest_local() { ls -1t "$BACKUP_DIR/$1"/$2 2>/dev/null | head -1; }
fetch_offsite() {  # $1 = sub folder (db|storage) -> prints local path of the newest file
  local name
  name=$(rclone lsf "$OFFSITE_REMOTE/$1" --files-only | sort | tail -1)
  [[ -n "$name" ]] || { echo "no off-site file in $OFFSITE_REMOTE/$1" >&2; return 1; }
  rclone copyto "$OFFSITE_REMOTE/$1/$name" "$tmp/$name"
  echo "$tmp/$name"
}
decrypt() {  # $1 = file; prints the decrypted path (or the file itself)
  if [[ "$1" == *.gpg ]]; then
    local pass="$tmp/pass"; (umask 077; printf '%s' "$BACKUP_PASSPHRASE" > "$pass")
    gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-file "$pass" -o "${1%.gpg}" -d "$1"
    echo "${1%.gpg}"
  else
    echo "$1"
  fi
}

case "$SRC" in
  latest) DBF=$(newest_local db 'marketing-*.db.gz'); MF=$(newest_local storage 'storage-*.tar.gz') ;;
  offsite-latest) DBF=$(fetch_offsite db); MF=""; [[ $MEDIA == 1 ]] && MF=$(fetch_offsite storage) ;;
  *) DBF="$SRC"; MF=$(newest_local storage 'storage-*.tar.gz') ;;
esac
[[ -n "${DBF:-}" && -f "$DBF" ]] || { echo "backup file not found" >&2; exit 1; }
DBF=$(decrypt "$DBF")
echo "restoring database from: $DBF"
gunzip -c "$DBF" > "$tmp/restore.db"
sqlite3 "$tmp/restore.db" 'PRAGMA integrity_check;' | grep -qx ok || { echo "backup failed the integrity check" >&2; exit 1; }

systemctl stop $SERVICE
db="$APP_DIR/backend/marketing.db"
[[ -f "$db" ]] && cp "$db" "$db.before-restore-$(date +%Y%m%d-%H%M%S)"
install -o mos -g mos -m 640 "$tmp/restore.db" "$db"
rm -f "$db-wal" "$db-shm"
if [[ $MEDIA == 1 && -n "${MF:-}" ]]; then
  MF=$(decrypt "$MF")
  echo "restoring media from: $MF"
  tar -xzf "$MF" -C "$APP_DIR/backend/var"
  chown -R mos:mos "$APP_DIR/backend/var/storage"
fi
systemctl start $SERVICE
sleep 3
curl -fsS http://127.0.0.1:8000/health >/dev/null && echo "restore done; the app is running." || echo "the app did not answer yet: journalctl -u $SERVICE -n 50"
