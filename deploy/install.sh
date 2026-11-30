#!/usr/bin/env bash
# Marketing OS — server installer / updater for Ubuntu 22.04 or 24.04 (ARM64 or x86_64), e.g. Oracle Cloud Always Free.
#
# Normally run for you by deploy\upload-to-server.bat from Windows. By hand:
#   sudo bash install.sh --code /tmp/mos-code.tar.gz [--data /tmp/mos-data.tar.gz] --domain NAME.duckdns.org \
#        [--duckdns-token TOKEN] [--email you@example.com]
#
# Safe to run again: an update replaces the code only; the database, media, videos and .env are kept.
set -Eeuo pipefail

APP_DIR=/opt/marketing-os
APP_USER=mos
CONF_DIR=/etc/marketing-os
BACKUP_DIR=/var/backups/marketing-os
SERVICE=marketing-os
PORT=8000

CODE="" DATA="" DOMAIN="" DUCKDNS_TOKEN="" EMAIL="" FORCE_DATA=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --code) CODE="$2"; shift 2 ;;
    --data) DATA="$2"; shift 2 ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    --duckdns-token) DUCKDNS_TOKEN="$2"; shift 2 ;;
    --email) EMAIL="$2"; shift 2 ;;
    --force-data) FORCE_DATA=1; shift ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

say()  { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m!! %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }
trap 'die "failed at line $LINENO: $BASH_COMMAND"' ERR

[[ $EUID -eq 0 ]] || die "run with sudo"
[[ -n "$CODE" && -f "$CODE" ]] || die "--code <archive.tar.gz> is required"
. /etc/os-release
[[ "${ID:-}" == "ubuntu" ]] || warn "tested on Ubuntu; this is ${PRETTY_NAME:-unknown}"

# Remember the domain/token between runs, so an update needs only --code.
mkdir -p "$CONF_DIR"; chmod 700 "$CONF_DIR"
if [[ -f "$CONF_DIR/deploy.env" ]]; then
  # shellcheck disable=SC1091
  . "$CONF_DIR/deploy.env"
fi
DOMAIN="${DOMAIN:-${SAVED_DOMAIN:-}}"; DUCKDNS_TOKEN="${DUCKDNS_TOKEN:-${SAVED_DUCKDNS_TOKEN:-}}"; EMAIL="${EMAIL:-${SAVED_EMAIL:-}}"
[[ -n "$DOMAIN" ]] || die "--domain is required the first time (e.g. marketing-os.duckdns.org)"
umask 077
cat > "$CONF_DIR/deploy.env" <<EOF
SAVED_DOMAIN='$DOMAIN'
SAVED_DUCKDNS_TOKEN='$DUCKDNS_TOKEN'
SAVED_EMAIL='$EMAIL'
EOF
umask 022

say "1/9 System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q curl ca-certificates gnupg debian-keyring debian-archive-keyring apt-transport-https \
  sqlite3 rclone gnupg rsync ffmpeg fonts-dejavu-core fonts-noto-core tzdata iptables-persistent netfilter-persistent >/dev/null
timedatectl set-timezone Asia/Riyadh 2>/dev/null || true

if ! command -v caddy >/dev/null; then
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -q && apt-get install -y -q caddy >/dev/null
fi
if ! command -v uv >/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh >/dev/null
fi

say "2/9 App user and folders"
id "$APP_USER" >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/$APP_USER --shell /usr/sbin/nologin "$APP_USER"
mkdir -p "$APP_DIR" "$BACKUP_DIR"

FIRST_RUN=0
[[ -f "$APP_DIR/backend/pyproject.toml" ]] || FIRST_RUN=1
if [[ $FIRST_RUN -eq 0 ]] && systemctl is-active --quiet "$SERVICE"; then
  say "Stopping the running service for the update"
  systemctl stop "$SERVICE-worker" 2>/dev/null || true   # workers first: no job is cut mid-write by the web stop
  systemctl stop "$SERVICE"
  if [[ -x "$APP_DIR/deploy/backup.sh" ]]; then "$APP_DIR/deploy/backup.sh" pre-update || warn "pre-update backup failed"; fi
fi

say "3/9 Code"
# Keep the running code: if the new version does not start, the update puts this one back by itself
# (and deploy/rollback.sh can do it by hand later).
PREV_DIR=${APP_DIR}-previous
CODE_EXCLUDES=(--exclude .env --exclude backend/.env --exclude backend/.venv --exclude backend/var --exclude tts-venv
               --exclude 'backend/marketing.db*')
if [[ $FIRST_RUN -eq 0 ]]; then
  mkdir -p "$PREV_DIR"
  rsync -a --delete "${CODE_EXCLUDES[@]}" "$APP_DIR/" "$PREV_DIR/"
fi
# The archive comes from `git archive`: it never contains .env, the database or var/storage, so those stay as they are.
tmp=$(mktemp -d); tar -xzf "$CODE" -C "$tmp"
for keep in .env backend/.env backend/marketing.db backend/marketing.db-wal backend/marketing.db-shm backend/var backend/.venv; do
  if [[ -e "$tmp/$keep" ]]; then rm -rf "${tmp:?}/$keep"; fi
done
cp -a "$tmp/." "$APP_DIR/"; rm -rf "$tmp"
sed -i 's/\r$//' "$APP_DIR"/deploy/*.sh   # a Windows checkout may have given them CRLF line endings

say "4/9 Data"
if [[ -n "$DATA" ]]; then
  [[ -f "$DATA" ]] || die "data archive not found: $DATA"
  if [[ -f "$APP_DIR/backend/marketing.db" && $FORCE_DATA -eq 0 ]]; then
    warn "a database already exists on the server; not overwriting it (use --force-data to replace it)"
  else
    if [[ -f "$APP_DIR/backend/marketing.db" ]]; then
      cp -a "$APP_DIR/backend/marketing.db" "$BACKUP_DIR/marketing.db.before-force-$(date +%Y%m%d-%H%M%S)"
      rm -f "$APP_DIR/backend/marketing.db-wal" "$APP_DIR/backend/marketing.db-shm"
    fi
    tar -xzf "$DATA" -C "$APP_DIR"
    # the archive carries the -wal file too (if any): opening the database below folds it in
    sqlite3 "$APP_DIR/backend/marketing.db" 'PRAGMA integrity_check;' | grep -qx ok || die "uploaded database failed its integrity check"
  fi
fi
mkdir -p "$APP_DIR/backend/var/storage"
chown -R "$APP_USER:$APP_USER" "$APP_DIR"

say "5/9 Python 3.11 environment and pinned packages"
# Run as the app user from a folder it can read: sudo keeps the caller's working directory (e.g. /home/ubuntu,
# mode 750), and uv looks for uv.toml / .python-version there ("Permission denied").
cd "$APP_DIR"
as_app() { sudo -u "$APP_USER" -H env UV_NO_CONFIG=1 UV_PYTHON_INSTALL_DIR=/home/$APP_USER/.local/share/uv/python "$@"; }
as_app uv python install 3.11 >/dev/null
[[ -x "$APP_DIR/backend/.venv/bin/python" ]] || as_app uv venv -q -p 3.11 "$APP_DIR/backend/.venv"
( cd "$APP_DIR/backend" && as_app uv pip install -q -p .venv/bin/python -r requirements.lock && as_app uv pip install -q -p .venv/bin/python -e . )
"$APP_DIR/backend/.venv/bin/python" -m playwright install-deps chromium >/dev/null
as_app "$APP_DIR/backend/.venv/bin/python" -m playwright install chromium >/dev/null || warn "Chromium not installed: designs use the built-in renderer"

say "6/9 Settings (.env)"
ENV_FILE="$APP_DIR/.env"
[[ -f "$ENV_FILE" ]] || cp "$APP_DIR/.env.example" "$ENV_FILE"
sed -i '1s/^\xEF\xBB\xBF//; s/\r$//' "$ENV_FILE"   # files edited on Windows (BOM, CRLF)
set_env() {  # set KEY=value (replaces an existing or commented line)
  local key="$1" value="$2"
  if grep -qE "^#?[[:space:]]*$key=" "$ENV_FILE"; then
    sed -i -E "s|^#?[[:space:]]*$key=.*|$key=$value|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}
get_env() { grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- | sed -E 's/[[:space:]]+#.*$//; s/^["'"'"']|["'"'"']$//g'; }
URL="https://$DOMAIN"
set_env PUBLIC_BASE_URL "$URL"
set_env META_REDIRECT_URI "$URL/api/v1/meta/callback"
set_env LINKEDIN_REDIRECT_URI "$URL/api/v1/linkedin/callback"
set_env CANVA_REDIRECT_URI "$URL/api/v1/canva/callback"
set_env WORKER_ENABLED true   # a PC .env may say false after the move; the server is the one that publishes
case "$(get_env DATABASE_URL)" in sqlite*|postgres*) ;; *) set_env DATABASE_URL "sqlite:///./marketing.db" ;; esac
case "$(get_env STORAGE_DIR)" in "") set_env STORAGE_DIR "./var/storage" ;; esac
GENERATED_PASSWORD=""
if [[ -z "$(get_env APP_PASSWORD)" ]]; then
  GENERATED_PASSWORD=$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 20)
  set_env APP_PASSWORD "$GENERATED_PASSWORD"
fi
[[ -n "$(get_env APP_USER)" ]] || set_env APP_USER admin
if [[ -z "$(get_env ENCRYPTION_KEY)" ]]; then
  set_env ENCRYPTION_KEY "$("$APP_DIR/backend/.venv/bin/python" -c 'from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())')"
fi
chown "$APP_USER:$APP_USER" "$ENV_FILE"; chmod 600 "$ENV_FILE"

say "7/9 Service, HTTPS and firewall"
cat > /etc/systemd/system/$SERVICE.service <<EOF
[Unit]
Description=Marketing OS
After=network-online.target
Wants=network-online.target

[Service]
User=$APP_USER
WorkingDirectory=$APP_DIR/backend
Environment=FFMPEG_BINARY=/usr/bin/ffmpeg
Environment=PYTHONUNBUFFERED=1
# the background workers run in their own service (below); this one only serves the website and the API
Environment=WORKER_ENABLED=false
Environment=WORKERS_EXTERNAL=true
ExecStart=$APP_DIR/backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port $PORT --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always
RestartSec=5
TimeoutStopSec=30
NoNewPrivileges=true
ProtectSystem=full
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

# Background workers (designs, publishing, results, campaigns, autopilot, studio videos) in their own process:
# a heavy render never slows the website, and a crash or memory spike in one never takes the other down.
cat > /etc/systemd/system/$SERVICE-worker.service <<EOF
[Unit]
Description=Marketing OS background workers
After=network-online.target $SERVICE.service
Wants=network-online.target

[Service]
User=$APP_USER
WorkingDirectory=$APP_DIR/backend
Environment=FFMPEG_BINARY=/usr/bin/ffmpeg
Environment=PYTHONUNBUFFERED=1
Environment=WORKER_ENABLED=true
ExecStart=$APP_DIR/backend/.venv/bin/python -m app.worker
Restart=always
RestartSec=10
TimeoutStopSec=60
MemoryMax=8G
NoNewPrivileges=true
ProtectSystem=full
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

{
  if [[ -n "$EMAIL" ]]; then printf '{\n\temail %s\n}\n\n' "$EMAIL"; fi
  cat <<EOF
$DOMAIN {
	encode gzip
	# Upload ceilings at the door, before a byte reaches the app, each a little above the app's own limit
	# (binary units, as the app counts): media library 300 MiB, studio UGC video 1 GiB, voice model 3 GiB.
	@voice_model path_regexp ^/api/v1/projects/[^/]+/voice/model\$
	request_body @voice_model {
		max_size 3100MiB
	}
	@ugc path /api/v1/studio/ugc
	request_body @ugc {
		max_size 1050MiB
	}
	@regular {
		not path_regexp ^/api/v1/projects/[^/]+/voice/model\$
		not path /api/v1/studio/ugc
	}
	request_body @regular {
		max_size 310MiB
	}
	reverse_proxy 127.0.0.1:$PORT {
		transport http {
			read_timeout 10m
			write_timeout 10m
		}
	}
}
EOF
} > /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null

# Oracle's Ubuntu images block everything but SSH in iptables (in addition to the cloud "security list").
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
else
  for p in 80 443; do
    iptables -C INPUT -p tcp --dport $p -m conntrack --ctstate NEW -j ACCEPT 2>/dev/null \
      || iptables -I INPUT 1 -p tcp --dport $p -m conntrack --ctstate NEW -j ACCEPT
  done
  netfilter-persistent save >/dev/null 2>&1 || true
fi

say "8/9 DuckDNS and daily backups"
if [[ -n "$DUCKDNS_TOKEN" && "$DOMAIN" == *.duckdns.org ]]; then
  sub="${DOMAIN%.duckdns.org}"
  cat > /usr/local/bin/marketing-os-duckdns <<EOF
#!/bin/sh
curl -fsS "https://www.duckdns.org/update?domains=$sub&token=$DUCKDNS_TOKEN&ip=" -o /dev/null
EOF
  chmod 700 /usr/local/bin/marketing-os-duckdns
  /usr/local/bin/marketing-os-duckdns || warn "DuckDNS update failed: check the token"
  echo "*/5 * * * * root /usr/local/bin/marketing-os-duckdns" > /etc/cron.d/marketing-os-duckdns
fi
chmod 755 "$APP_DIR/deploy/backup.sh" "$APP_DIR/deploy/restore.sh" "$APP_DIR/deploy/offsite-setup.sh" "$APP_DIR/deploy/rollback.sh" "$APP_DIR/deploy/setup-voice-clone.sh"
[[ -f "$CONF_DIR/backup.env" ]] || warn "no off-site backup yet: run  sudo $APP_DIR/deploy/offsite-setup.sh"
cat > /etc/systemd/system/$SERVICE-backup.service <<EOF
[Unit]
Description=Marketing OS daily backup

[Service]
Type=oneshot
ExecStart=$APP_DIR/deploy/backup.sh daily
EOF
cat > /etc/systemd/system/$SERVICE-backup.timer <<EOF
[Unit]
Description=Marketing OS daily backup at 03:30

[Timer]
OnCalendar=*-*-* 03:30:00
Persistent=true

[Install]
WantedBy=timers.target
EOF

say "9/9 Start"
systemctl daemon-reload
systemctl enable --now $SERVICE >/dev/null
systemctl restart $SERVICE >/dev/null   # pick up a changed unit (web + workers split) on an update
# the web service migrates the database at start-up; start the workers once it answers
for _ in $(seq 1 30); do curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && break; sleep 2; done
systemctl enable $SERVICE-worker >/dev/null
systemctl restart $SERVICE-worker
systemctl enable --now $SERVICE-backup.timer >/dev/null
systemctl reload caddy 2>/dev/null || systemctl restart caddy

ok=0
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
if [[ $ok -ne 1 ]]; then
  journalctl -u $SERVICE -n 40 --no-pager
  if [[ $FIRST_RUN -eq 0 && -d "$PREV_DIR/backend" ]]; then
    warn "the new version did not start: putting the previous version back"
    systemctl stop $SERVICE-worker $SERVICE 2>/dev/null || true
    rsync -a --delete "${CODE_EXCLUDES[@]}" "$PREV_DIR/" "$APP_DIR/"
    chown -R "$APP_USER:$APP_USER" "$APP_DIR"
    systemctl start $SERVICE; sleep 5; systemctl start $SERVICE-worker
    curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 \
      && die "UPDATE ROLLED BACK: the site runs the previous version again. Send the log above to fix the new one." \
      || die "the new version failed AND the previous one did not start: run  sudo $APP_DIR/deploy/rollback.sh --with-db"
  fi
  die "the app did not start (log above)"
fi

echo
echo "================================================================"
echo " Marketing OS is running:  $URL"
echo " Login user: $(get_env APP_USER)"
if [[ -n "$GENERATED_PASSWORD" ]]; then
  echo " Login password (generated, save it now): $GENERATED_PASSWORD"
else
  echo " Login password: the APP_PASSWORD from your .env"
fi
echo " Logs:     sudo journalctl -u $SERVICE -f   (workers: -u $SERVICE-worker)"
echo " Restart:  sudo systemctl restart $SERVICE"
echo " Backups:  $BACKUP_DIR (daily 03:30)"
echo " HTTPS certificate: issued automatically on the first visit (needs ports 80/443 open in Oracle)."
echo "================================================================"
