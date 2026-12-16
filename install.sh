#!/bin/bash
# Installs Help Agent on a Mac and keeps it running in the background.
# Everything is inside main() so a half-downloaded script does nothing.

fail() { printf '\n%s\n' "$1" >&2; exit 1; }

main() {
  set -e
  [ "$(uname)" = "Darwin" ] || fail "This installer is for Macs. See the README for Windows."
  server="$1" token="$2"
  case "$server" in https://*) ;; *) fail "Use the install command printed by your Help Agent server." ;; esac
  [[ "$server$token" =~ ^[A-Za-z0-9:/._-]+$ && -n "$token" ]] || fail "That server address or token is not valid."
  repo="https://github.com/petelarper/HelpAgent"
  work="$(mktemp -d)"
  trap 'hdiutil detach "$work/mnt" -quiet -force >/dev/null 2>&1 || true; rm -rf "$work"' EXIT

  if [ "$(uname -m)" = "arm64" ]; then
    echo "Downloading Help Agent..."
    curl -fSL "$repo/releases/latest/download/HelpAgent.dmg" -o "$work/HelpAgent.dmg" </dev/null || fail "Download failed."
    hdiutil attach "$work/HelpAgent.dmg" -nobrowse -readonly -quiet -mountpoint "$work/mnt"
    app="$work/mnt/HelpAgent.app"
  else
    # the released app is for Apple silicon, so build it on Intel Macs
    python3 -c 'import sys, venv; sys.exit(sys.version_info < (3, 10))' </dev/null 2>/dev/null ||
      fail "Install Python 3.10 or newer from python.org, then run this again."
    curl -fsSL "$repo/archive/refs/heads/main.zip" -o "$work/src.zip" </dev/null || fail "Download failed."
    unzip -q "$work/src.zip" -d "$work/src"
    bash "$work"/src/*/build.command </dev/null || fail "The build failed."
    app="$(echo "$work"/src/*/dist/HelpAgent.app)"
  fi

  dest="/Applications"
  [ -w "$dest" ] || dest="$HOME/Applications"
  mkdir -p "$dest" "$HOME/Library/LaunchAgents"
  job="gui/$(id -u)"
  plist="$HOME/Library/LaunchAgents/local.helpagent.plist"
  launchctl bootout "$job/local.helpagent" >/dev/null 2>&1 || true
  pkill -f "HelpAgent.app/Contents/MacOS/HelpAgent" || true
  rm -rf "$dest/HelpAgent.app"
  cp -R "$app" "$dest/"
  xattr -dr com.apple.quarantine "$dest/HelpAgent.app" >/dev/null 2>&1 || true

  cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
  <key>Label</key><string>local.helpagent</string>
  <key>ProgramArguments</key><array>
    <string>$dest/HelpAgent.app/Contents/MacOS/HelpAgent</string><string>--background</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
</dict></plist>
PLIST
  data="$HOME/Library/Application Support/HelpAgent"
  mkdir -p "$data"
  (umask 077; printf '{"server": "%s", "token": "%s"}\n' "$server" "$token" > "$data/config.json")
  sleep 1
  launchctl bootstrap "$job" "$plist"
  echo "Installed. Help Agent is running in the background."
}

main "$@"
