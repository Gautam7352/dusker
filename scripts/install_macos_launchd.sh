#!/usr/bin/env bash
# Registers Dusker background daemon as a macOS LaunchAgent
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLIST_PATH="$HOME/Library/LaunchAgents/com.dusker.daemon.plist"

mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.dusker.daemon</string>
    <key>ProgramArguments</key>
    <array>
        <string>${REPO_ROOT}/daemon/bin/duskerd</string>
        <string>-config</string>
        <string>${REPO_ROOT}/config.yaml</string>
        <string>-agent-dir</string>
        <string>${REPO_ROOT}/agent</string>
    </array>
    <key>WorkingDirectory</key>
    <string>${REPO_ROOT}</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
</dict>
</plist>
EOF

launchctl unload "$PLIST_PATH" >/dev/null 2>&1 || true
launchctl load "$PLIST_PATH"
echo "Loaded macOS LaunchAgent: $PLIST_PATH"
