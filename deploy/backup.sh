#!/usr/bin/env bash
# Marketing OS backup: a consistent copy of the database every day (kept 14 days), the settings, and
# the media/designs/videos folder once a week on Sunday night (kept 2 weeks).
# "pre-update" (run while the site is stopped for an update) copies only the database and settings, so an
# update never keeps the site down for long: code updates do not touch the media files.
#
# Off-site copy (strongly recommended — a copy on the same server is lost with the server):
#   /etc/marketing-os/backup.env may set
#     OFFSITE_REMOTE=gdrive:marketing-os-backups   # any rclone remote:path (Google Drive, Oracle Object Storage, ...)
#     BACKUP_PASSPHRASE=long-random-secret          # files are encrypted (gpg AES256) before they leave the server
#     OFFSITE_KEEP_DAYS=30                          # older off-site copies are deleted
#     HEALTHCHECK_URL=https://hc-ping.com/<uuid>    # pinged on success, <url>/fail on failure
#   Set it up with: sudo /opt/marketing-os/deploy/offsite-setup.sh   (see docs/deploy-oracle-ar.md, section 9)
#
# Usage: backup.sh daily | pre-update
# Restore: deploy/restore.sh (or docs/deploy-oracle-ar.md, "الاستعادة").
set -Eeuo pipefail

APP_DIR=${APP_DIR:-/opt/marketing-os}
BACKUP_DIR=${BACKUP_DIR:-/var/backups/marketing-os}
BACKUP_ENV=${BACKUP_ENV:-/etc/marketing-os/backup.env}
DB="$APP_DIR/backend/marketing.db"
STORAGE="$APP_DIR/backend/var/storage"
KIND="${1:-daily}"
STAMP=$(date +%Y%m%d-%H%M%S)

OFFSITE_REMOTE="" BACKUP_PASSPHRASE="" OFFSITE_KEEP_DAYS=30 HEALTHCHECK_URL=""
if [[ -f "$BACKUP_ENV" ]]; then
  # shellcheck disable=SC1090
  . "$BACKUP_ENV"
fi

STATUS_FILE="$APP_DIR/backend/var/backup-status.json"   # read by the app's "System status" page
write_status() {  # $1 = offsite: ok | failed | off   $2 = why it failed (shown on the app's System page)
  mkdir -p "$(dirname "$STATUS_FILE")"
  local err
  err=$(printf '%s' "${2:-}" | tr '\n\r\t' '   ' | sed 's/\\/\\\\/g; s/"/\\"/g' | cut -c1-600)
  printf '{"at": "%s", "kind": "%s", "offsite": "%s", "files": %s, "remote": "%s", "error": "%s"}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" "$KIND" "$1" "${#made[@]}" "${OFFSITE_REMOTE%%:*}" "$err" > "$STATUS_FILE" 2>/dev/null && chmod 644 "$STATUS_FILE" 2>/dev/null || true
}

ping_hc() {  # $1 = "" (success) or "/fail"
  [[ "$HEALTHCHECK_URL" =~ ^https?://[^[:space:]]+$ ]] && curl -fsS -m 10 --retry 3 "$HEALTHCHECK_URL$1" -o /dev/null || true
}
trap 'echo "backup FAILED at line $LINENO" >&2; ping_hc /fail' ERR

mkdir -p "$BACKUP_DIR/db" "$BACKUP_DIR/storage" "$BACKUP_DIR/env"
chmod 700 "$BACKUP_DIR"
made=()

if [[ -f "$DB" ]]; then
  # sqlite's online backup is consistent even while the app is writing (WAL)
  sqlite3 "$DB" ".backup '$BACKUP_DIR/db/marketing-$KIND-$STAMP.db'"
  sqlite3 "$BACKUP_DIR/db/marketing-$KIND-$STAMP.db" 'PRAGMA integrity_check;' | grep -qx ok
  gzip -f "$BACKUP_DIR/db/marketing-$KIND-$STAMP.db"
  made+=("$BACKUP_DIR/db/marketing-$KIND-$STAMP.db.gz")
fi
if [[ -f "$APP_DIR/.env" ]]; then
  install -m 600 "$APP_DIR/.env" "$BACKUP_DIR/env/env-$STAMP"
  made+=("$BACKUP_DIR/env/env-$STAMP")
fi

# media, designs and videos: weekly (Sunday night), never during an update
if [[ "$KIND" == "daily" && "$(date +%u)" == "7" ]] && [[ -d "$STORAGE" ]]; then
  tar -czf "$BACKUP_DIR/storage/storage-$KIND-$STAMP.tar.gz" -C "$APP_DIR/backend/var" storage
  made+=("$BACKUP_DIR/storage/storage-$KIND-$STAMP.tar.gz")
fi

find "$BACKUP_DIR/db" -name 'marketing-*.db.gz' -mtime +14 -delete
find "$BACKUP_DIR/env" -name 'env-*' -mtime +14 -delete
find "$BACKUP_DIR/storage" -name 'storage-*.tar.gz' -mtime +14 -delete

# ---- off-site copy: encrypted, then uploaded with rclone ----
if [[ -n "$OFFSITE_REMOTE" ]]; then
  command -v rclone >/dev/null || { echo "OFFSITE_REMOTE is set but rclone is not installed" >&2; write_status failed "rclone is not installed"; false; }
  [[ -n "$BACKUP_PASSPHRASE" ]] || { echo "BACKUP_PASSPHRASE is required for the off-site copy" >&2; write_status failed "BACKUP_PASSPHRASE is missing in $BACKUP_ENV"; false; }
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  pass="$tmp/pass"; (umask 077; printf '%s' "$BACKUP_PASSPHRASE" > "$pass")
  for f in "${made[@]}"; do
    sub=$(basename "$(dirname "$f")")  # db | env | storage
    mkdir -p "$tmp/$sub"
    gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-file "$pass" \
        --symmetric --cipher-algo AES256 -o "$tmp/$sub/$(basename "$f").gpg" "$f"
  done
  rm -f "$pass"
  # bounded: a slow or rate-limited remote (Google Drive "quota exceeded") must never hang a backup or an update
  limit=$([[ "$KIND" == "pre-update" ]] && echo 120 || echo 1800)
  rlog="$tmp.rclone.log"
  if ! timeout "$limit" rclone copy "$tmp" "$OFFSITE_REMOTE" --exclude pass --retries 2 --low-level-retries 3 \
       --timeout 60s --contimeout 15s --quiet 2> >(tee "$rlog" >&2); then
    sleep 1  # let tee finish writing
    # the readable part: rclone's last ERROR line + Google's reason code (the JSON details are long)
    why=$( { grep -E 'ERROR|Failed' "$rlog" 2>/dev/null | tail -1 | cut -c1-300
             grep -oE 'userRateLimitExceeded|rateLimitExceeded|RATE_LIMIT_EXCEEDED|storageQuotaExceeded|invalid_grant|unauthorized_client' \
               "$rlog" 2>/dev/null | sort -u; } | tr '\n' ' ')
    [[ -n "$why" ]] || why="no answer within ${limit}s (slow or rate-limited remote)"
    rm -f "$rlog"
    echo "WARNING: the off-site upload failed or took longer than ${limit}s; the local copy is fine: $why" >&2
    ping_hc /fail
    write_status failed "$why"
    echo "backup ($KIND) done locally: $BACKUP_DIR"
    exit 0
  fi
  rm -f "$rlog"
  timeout 300 rclone delete "$OFFSITE_REMOTE" --min-age "${OFFSITE_KEEP_DAYS}d" --quiet || true
  echo "off-site copy uploaded to $OFFSITE_REMOTE (${#made[@]} files, encrypted)"
  write_status ok
else
  echo "WARNING: no off-site copy (OFFSITE_REMOTE not set in $BACKUP_ENV) — the backups live on this server only" >&2
  write_status off
fi

ping_hc ""
echo "backup ($KIND) done: $BACKUP_DIR"
