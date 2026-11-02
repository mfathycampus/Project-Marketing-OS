#!/usr/bin/env bash
# One-time setup of the off-site (encrypted) backup copy. Run on the server:
#   sudo /opt/marketing-os/deploy/offsite-setup.sh
# It installs rclone, lets you connect a remote (Google Drive is the easiest), creates a backup passphrase,
# writes /etc/marketing-os/backup.env and runs a first backup to prove it works.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
CONF=/etc/marketing-os/backup.env
APP_DIR=${APP_DIR:-/opt/marketing-os}

say() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }

say "1/4 rclone"
if ! command -v rclone >/dev/null; then
  apt-get update -q && apt-get install -y -q rclone gnupg >/dev/null
fi
rclone version | head -1

say "2/4 Connect a storage remote"
echo "Existing remotes: $(rclone listremotes | tr '\n' ' ')"
echo "If none fits, the rclone wizard opens now. For Google Drive: n (new) -> name: gdrive -> storage: drive ->"
echo "leave client id/secret empty -> scope 1 -> 'Use web browser to automatically authenticate?' = n, then run the"
echo "shown 'rclone authorize \"drive\" ...' command on your Windows PC (rclone.org/downloads) and paste the result back."
read -r -p "Open the rclone wizard now? [y/N] " a
[[ "${a,,}" == y* ]] && rclone config
read -r -p "Remote and folder for the backups (e.g. gdrive:marketing-os-backups): " REMOTE
[[ "$REMOTE" == *:* ]] || { echo "must look like name:folder" >&2; exit 1; }
rclone mkdir "$REMOTE"
rclone lsd "${REMOTE%%:*}:" >/dev/null

say "3/4 Passphrase and settings"
PASS=""
if [[ -f "$CONF" ]]; then
  # shellcheck disable=SC1090
  . "$CONF"; PASS="${BACKUP_PASSPHRASE:-}"
fi
if [[ -z "$PASS" ]]; then
  PASS=$(openssl rand -base64 30 | tr -d '\n=+/')
  NEW=1
fi
read -r -p "Healthchecks.io ping URL (optional, Enter to skip): " HC
umask 077
mkdir -p "$(dirname "$CONF")"
cat > "$CONF" <<EOF
OFFSITE_REMOTE='$REMOTE'
BACKUP_PASSPHRASE='$PASS'
OFFSITE_KEEP_DAYS=30
HEALTHCHECK_URL='$HC'
EOF
chmod 600 "$CONF"
cp /root/.config/rclone/rclone.conf "$(dirname "$CONF")/rclone.conf.bak" 2>/dev/null || true

say "4/4 First backup"
"$APP_DIR/deploy/backup.sh" daily
rclone ls "$REMOTE" | tail -5

if [[ "${NEW:-0}" == 1 ]]; then
  printf '\n\033[1;33m!! SAVE THIS PASSPHRASE in your password manager NOW. Without it the off-site copies cannot be opened:\033[0m\n\n    %s\n\n' "$PASS"
fi
echo "Done. Daily backups at 03:30 now also go (encrypted) to $REMOTE."
