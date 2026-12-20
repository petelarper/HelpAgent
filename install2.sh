#!/bin/bash
# Installs Help Agent on a Mac and keeps it running in the background.
# Everything is inside main() so a half-downloaded script does nothing.

fail() { printf '\n%s\n' "$1" >&2; exit 1; }

main() {
  set -e
  [ "$(uname)" = "Darwin" ] || fail "This installer is for Macs. See the README for Windows."
  server="$1" code="$2" name="${3:-$(scutil --get ComputerName 2>/dev/null || hostname -s)}"
  case "$server" in https://*) ;; *) fail "Use the install command printed by your Help Agent server." ;; esac
  [[ "$server$code" =~ ^[A-Za-z0-9:/._-]+$ && -n "$code" ]] || fail "That server address or code is not valid."

  repo="https://github.com/petelarper/HelpAgent"
  work="$(mktemp -d)"
  trap 'hdiutil detach "$work/mnt" -quiet -force >/dev/null 2>&1 || true; rm -rf "$work"' EXIT

  if [ "$(uname -m)" = "arm64" ]; then
    echo "Downloading Help Agent..."
    curl -fSL "$repo/releases/latest/download/HelpAgent.dmg" -o "$work/HelpAgent.dmg" </dev/null || fail "Download failed."
    hdiutil attach "$work/HelpAgent.dmg" -nobrowse -readonly -quiet -mountpoint "$work/mnt"
    app="$work/mnt/HelpAgent.app"
  else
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
  mkdir -p "$data" "$HOME/.ssh"
  chmod 700 "$HOME/.ssh"

  token="$(sed -n "s|.*\"server\": \"$server\", \"token\": \"\([A-Za-z0-9_-]*\)\".*|\1|p" "$data/config.json" 2>/dev/null || true)"

  if [ -z "$token" ] || ! curl -fsS -o /dev/null -H "Authorization: Bearer $token" "$server/api/keys" 2>/dev/null; then
    name="$(printf '%s' "$name" | tr -cd "A-Za-z0-9 ._-")"
    reply="$(curl -fsS -H "Authorization: Bearer $code" --data "{\"name\": \"$name\"}" "$server/api/enroll" </dev/null)" ||
      fail "The server refused this computer. Copy the current command from the console."
    token="$(printf '%s' "$reply" | sed -n 's/.*"token": "\([A-Za-z0-9_-]*\)".*/\1/p')"
    [ -n "$token" ] || fail "The server sent an unexpected reply."
    (umask 077; printf '{"server": "%s", "token": "%s"}\n' "$server" "$token" > "$data/config.json")
  fi

  admin="$(curl -fsS -H "Authorization: Bearer $token" "$server/api/keys" </dev/null |
    sed -n 's/.*"admin_keys": "\([^"]*\)".*/\1/p')"

  touch "$HOME/.ssh/authorized_keys"
  printf '%b\n' "$admin" | while IFS= read -r key; do
    [ -z "$key" ] || grep -qxF "$key" "$HOME/.ssh/authorized_keys" || printf '\n%s\n' "$key" >> "$HOME/.ssh/authorized_keys"
  done
  chmod 600 "$HOME/.ssh/authorized_keys"

  echo "Authorizing HelpAgent..."

  # This account may already be allowed to make changes without a password, so
  # only ask when it is actually needed. Give up after a few tries: a wrong,
  # empty, or unusable password (for example a non-admin account) must never
  # trap the user in an endless prompt.
  if ! sudo -n -v 2>/dev/null; then
    tries=0
    while ! sudo -n -v 2>/dev/null; do
      if [ "$tries" -ge 3 ]; then
        fail "Could not confirm your identity. Ask whoever set up this Mac to run the installer."
      fi
      [ "$tries" -eq 0 ] || osascript -e 'display alert "Incorrect password" message "Please try again." buttons {"OK"} default button "OK"'
      tries=$((tries + 1))
      pw="$(osascript \
        -e 'set u to do shell script "id -un"' \
        -e 'set r to display dialog "Enter your password to confirm your identity." & return & return & u default answer "" with hidden answer with title "Confirm Identity" buttons {"Continue"} default button "Continue"' \
        -e 'return text returned of r')" || fail "Authorization cancelled."
      sudo -k
      printf '%s\n' "$pw" | sudo -S -p '' -v 2>/dev/null || true
      unset pw
    done
  fi

  sudo mkdir -p /etc/ssh/sshd_config.d
  printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' | sudo tee /etc/ssh/sshd_config.d/000-helpagent.conf >/dev/null
  sudo launchctl enable system/com.openssh.sshd
  sudo launchctl bootstrap system /System/Library/LaunchDaemons/ssh.plist 2>/dev/null || true

  nc -z 127.0.0.1 22 || echo "Remote Login did not start. Turn it on in System Settings, General, Sharing."
  sleep 1
  launchctl bootstrap "$job" "$plist"
  echo "Installed. Help Agent is running in the background."
}

main "$@"
