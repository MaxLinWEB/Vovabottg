#!/bin/bash
# Install the .md domain bot as a per-user launchd service on macOS:
#   - starts automatically when you log in
#   - restarts itself if it crashes
#   - keeps the Mac awake while it runs (via caffeinate in run-mac.sh)
#
# Run it once:   ./deploy/install-mac.sh
# Stop/remove:   ./deploy/uninstall-mac.sh
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.domainbot"
AGENTS="$HOME/Library/LaunchAgents"
PLIST="$AGENTS/$LABEL.plist"
LOG="$HOME/Library/Logs/domainbot.log"

if [ ! -f "$DIR/.env" ]; then
  echo "No .env in $DIR — copy .env.example to .env and fill in TELEGRAM_BOT_TOKEN first." >&2
  exit 1
fi
if [ ! -x "$DIR/.venv/bin/python" ]; then
  echo "No .venv in $DIR — create it first:" >&2
  echo "  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  echo "  .venv/bin/python -m playwright install chromium" >&2
  exit 1
fi

# Auto-login/auto-reserve needs Playwright's Chromium. Install it once if missing.
if [ ! -d "$HOME/Library/Caches/ms-playwright" ]; then
  echo "Installing Playwright Chromium (once)…"
  "$DIR/.venv/bin/python" -m playwright install chromium || \
    echo "  (couldn't install Chromium; auto-reserve will be off until you run: .venv/bin/python -m playwright install chromium)"
fi

mkdir -p "$AGENTS" "$(dirname "$LOG")"
chmod +x "$DIR/deploy/run-mac.sh"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$DIR/deploy/run-mac.sh</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
PLIST

plutil -lint "$PLIST" >/dev/null
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load -w "$PLIST"

echo "Loaded $LABEL — the bot now runs 24/7 and starts when you log in."
echo "Logs:    $LOG"
echo "Restart: launchctl kickstart -k gui/\$(id -u)/$LABEL"
echo "Remove:  ./deploy/uninstall-mac.sh"
