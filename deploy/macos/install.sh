#!/bin/zsh
# Install (or reinstall) homecenter as a launchd agent for this user: it starts at login,
# restarts if it stops, and logs to ~/Library/Logs/homecenter.log.
#   deploy/macos/install.sh            install and start
#   deploy/macos/install.sh uninstall  stop and remove
set -eu
LABEL=local.homecenter.run
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
REPO="${0:A:h:h:h}"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
if [ "${1:-}" = uninstall ]; then
  rm -f "$PLIST"; echo "removed $LABEL"; exit 0
fi
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/bin/zsh</string><string>$REPO/deploy/macos/run.sh</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/homecenter.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/homecenter.log</string>
</dict>
</plist>
PLIST
plutil -lint "$PLIST" >/dev/null
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "installed $LABEL; log: ~/Library/Logs/homecenter.log"
