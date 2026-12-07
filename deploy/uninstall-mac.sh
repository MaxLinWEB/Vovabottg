#!/bin/bash
# Stop and remove the launchd service installed by install-mac.sh.
set -euo pipefail

LABEL="com.domainbot"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl unload "$PLIST" 2>/dev/null || true
rm -f "$PLIST"
echo "Removed $LABEL. The bot will no longer start on login."
echo "Your watchlist (data/) and nic.md login (data/nic-profile) are kept."
