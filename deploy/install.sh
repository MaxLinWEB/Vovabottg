#!/usr/bin/env bash
# Install or update the bot on an Ubuntu server (Oracle Cloud Always Free works).
# Run from the uploaded project folder:   sudo ./deploy/install.sh
# Safe to run again after uploading new code: it updates and restarts the bot.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run it with sudo: sudo ./deploy/install.sh" >&2
  exit 1
fi

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP=/opt/domainbot
ENV_FILE=/etc/domainbot.env

echo "==> Packages"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv >/dev/null
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || {
  echo "Python 3.10+ is needed (python-telegram-bot 22). Use the Ubuntu 22.04 or 24.04 image." >&2
  exit 1
}

echo "==> Outbound connectivity"
timeout 8 bash -c '</dev/tcp/whois.nic.md/43' && echo "    whois.nic.md:43 ok" || echo "    WARNING: can't reach whois.nic.md:43"
timeout 8 bash -c '</dev/tcp/api.telegram.org/443' && echo "    api.telegram.org:443 ok" || echo "    WARNING: can't reach api.telegram.org:443"

echo "==> Service user"
id domainbot &>/dev/null || useradd --system --no-create-home --home-dir /var/lib/domainbot --shell /usr/sbin/nologin domainbot

echo "==> Code -> $APP"
mkdir -p "$APP"
rm -rf "$APP/domainbot"
cp -r "$SRC/domainbot" "$SRC/requirements.txt" "$APP/"
find "$APP/domainbot" -name '__pycache__' -prune -exec rm -rf {} +
[[ -x "$APP/venv/bin/python" ]] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r "$APP/requirements.txt"
export PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
"$APP/venv/bin/python" -m playwright install --with-deps chromium >/dev/null 2>&1 \
  || "$APP/venv/bin/python" -m playwright install chromium >/dev/null 2>&1 \
  || echo "    WARNING: Playwright Chromium install failed; auto-reserve will be off"
chmod -R a+rX /opt/ms-playwright 2>/dev/null || true
"$APP/venv/bin/python" -m compileall -q "$APP/domainbot"

echo "==> Settings"
if [[ ! -f "$ENV_FILE" ]]; then
  if [[ -f "$SRC/.env" ]]; then
    install -m 600 -o root -g root "$SRC/.env" "$ENV_FILE"
    chmod 600 "$SRC/.env"
    echo "    copied .env -> $ENV_FILE"
  else
    install -m 600 -o root -g root "$SRC/.env.example" "$ENV_FILE"
    echo "    created $ENV_FILE from the example. Put your bot token in it:"
    echo "      sudo nano $ENV_FILE && sudo systemctl restart domainbot"
  fi
else
  echo "    keeping existing $ENV_FILE"
fi

echo "==> systemd"
install -m 644 "$SRC/deploy/domainbot.service" /etc/systemd/system/domainbot.service
systemctl daemon-reload
systemctl enable domainbot >/dev/null
systemctl restart domainbot
sleep 3
systemctl --no-pager --lines=15 status domainbot || true

echo
echo "Done. Live logs: sudo journalctl -u domainbot -f"
