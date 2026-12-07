#!/bin/bash
# Dublu-click: mută botul în ~/DomainBot (macOS nu lasă serviciile să citească din Downloads),
# pregătește Python-ul și pornește botul ca serviciu macOS.
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/DomainBot"
set -e

# 0) Oprește serviciul care pică (dacă există)
launchctl unload "$HOME/Library/LaunchAgents/com.domainbot.plist" 2>/dev/null || true

# 1) Copiază proiectul în ~/DomainBot (fără .venv; păstrează .env, data/, baza de date, profilul nic)
if [ "$SRC" != "$DEST" ]; then
  echo "📦 Copiez proiectul în $DEST ..."
  mkdir -p "$DEST"
  EXCL=""
  [ -d "$DEST/data" ] && EXCL="--exclude /data"   # păstrează baza de date și sesiunea nic din ~/DomainBot
  rsync -a --exclude '.venv' --exclude '.venv-vechi-*' --exclude '__pycache__' --exclude '.env' --exclude '.DS_Store' $EXCL "$SRC/" "$DEST/"
  # Prima dată păstrăm .env-ul deja completat în folderul din care s-a dat dublu-click.
  if [ -f "$SRC/.env" ] && [ ! -f "$DEST/.env" ]; then cp "$SRC/.env" "$DEST/.env"; fi
fi
cd "$DEST"

# .env: dacă lipsește sau e gol, dar în folderul sursă există unul completat, îl folosim pe acela.
if [ ! -f .env ]; then cp .env.example .env; fi
if [ "$SRC" != "$DEST" ] && [ -f "$SRC/.env" ]; then
  if ! grep -qE '^TELEGRAM_BOT_TOKEN=.+' .env && grep -qE '^TELEGRAM_BOT_TOKEN=.+' "$SRC/.env"; then
    cp "$SRC/.env" .env
    echo "🔁 Am preluat .env completat din folderul din care ai dat dublu-click."
  fi
fi

# Verifică ce lipsește și deschide .env o singură dată, până e completat.
missing=""
grep -qE '^TELEGRAM_BOT_TOKEN=.+' .env || missing="TELEGRAM_BOT_TOKEN"
grep -qE '^NIC_EMAIL=.+' .env || missing="$missing NIC_EMAIL"
grep -qE '^NIC_PASSWORD=.+' .env || missing="$missing NIC_PASSWORD"
if [ -n "$missing" ]; then
  echo "📝 Lipsește din .env: $missing"
  echo "   Completează și salvează (CLAIM_ENABLED=true ca să pornească browserul)."
  open -e .env
  while :; do
    read -p "Apasă Enter după ce ai salvat .env... " _
    grep -qE '^TELEGRAM_BOT_TOKEN=.+' .env || { echo "TELEGRAM_BOT_TOKEN încă e gol."; continue; }
    grep -qE '^NIC_EMAIL=.+' .env || { echo "NIC_EMAIL încă e gol (sau pune CLAIM_ENABLED=false)."; continue; }
    grep -qE '^NIC_PASSWORD=.+' .env || { echo "NIC_PASSWORD încă e gol."; continue; }
    break
  done
fi

# Sesiune nic.md nouă (la cerere): șterge profilul Chromium vechi după ce serviciul e oprit
if [ -f .reset-nic-profile ]; then
  sleep 2; pkill -f "data/nic-profile" 2>/dev/null || true; sleep 1
  rm -rf data/nic-profile && rm -f .reset-nic-profile
  echo "🧹 Sesiunea nic.md veche a fost ștearsă — te loghezi din nou în fereastra Chromium."
fi

# 2) Python >= 3.10
PY=""
for c in python3.13 python3.12 python3.11 python3.10 /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
if [ -z "$PY" ]; then
  echo "❌ Nu am găsit Python 3.10+. Instalează-l de pe https://www.python.org/downloads/macos/ și reîncearcă."
  read -p "Enter pentru a închide..."; exit 1
fi
echo "✅ Python: $("$PY" --version)"

# 3) .venv pentru acest folder
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c 'import telegram, playwright' 2>/dev/null; then
  rm -rf .venv
  echo "⏳ Instalez pachetele (1-3 minute, o singură dată)..."
  "$PY" -m venv .venv
  .venv/bin/pip install --upgrade pip -q
  .venv/bin/pip install -r requirements.txt -q
  .venv/bin/python -m playwright install chromium
fi
echo "✅ Mediul Python e gata."

# 4) Serviciul, din ~/DomainBot
chmod +x deploy/*.sh "Porneste botul.command"
: > "$HOME/Library/Logs/domainbot.log"
./deploy/install-mac.sh
launchctl kickstart -k gui/$(id -u)/com.domainbot 2>/dev/null || true
echo
echo "✅ Botul rulează din $DEST. Log-uri live mai jos (poți închide fereastra):"
echo "--------------------------------------------------------------"
sleep 5
tail -n 40 -f "$HOME/Library/Logs/domainbot.log"
