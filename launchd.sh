#!/bin/sh
# Run the dashboard as a macOS LaunchAgent: starts at login, restarts if it dies.
#   ./launchd.sh install     write the plist and start the server
#   ./launchd.sh restart     restart it (needed after any Python change)
#   ./launchd.sh status      show launchd state and the port listener
#   ./launchd.sh uninstall   stop it and remove the plist
set -eu

LABEL=com.usage-dashboard.server
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/usage-dashboard.log"
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3)"
DOMAIN="gui/$(id -u)"

case "${1:-}" in
install)
  mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PY</string>
    <string>$DIR/server.py</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>EnvironmentVariables</key>
  <dict><key>PYTHONUNBUFFERED</key><string>1</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Background</string>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  launchctl bootstrap "$DOMAIN" "$PLIST"
  echo "installed: http://127.0.0.1:8765/  (log: $LOG)"
  ;;
restart)   launchctl kickstart -k "$DOMAIN/$LABEL" ;;
status)    launchctl print "$DOMAIN/$LABEL" | grep -E '^\s*(state|pid|last exit code) ' || true
           lsof -nP -iTCP:8765 -sTCP:LISTEN || echo "nothing listening on 8765" ;;
uninstall) launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
           rm -f "$PLIST"; echo "removed" ;;
*) sed -n '2,7p' "$0"; exit 1 ;;
esac
