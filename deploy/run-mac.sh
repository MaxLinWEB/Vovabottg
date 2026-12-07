#!/bin/bash
# Launched by launchd (see install-mac.sh). Runs the bot and keeps the Mac awake
# while it runs, so overnight watching doesn't pause when the machine would sleep.
# caffeinate's -s only holds on AC power, so keep the Mac plugged in overnight.
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"

set -a
. ./.env
set +a

# -i no idle sleep, -m no disk sleep, -s no system sleep (on AC). Holds while python runs.
exec /usr/bin/caffeinate -ims .venv/bin/python -m domainbot
