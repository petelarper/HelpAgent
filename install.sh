#!/bin/bash
# Installs Help Agent on a Mac and keeps it running in the background.
# Everything is inside main() so a half-downloaded script does nothing.

fail() { printf '\n%s\n' "$1" >&2; exit 1; }

# Runs $1 as an AppleScript action on the Terminal tab running this script (found by its tty).
# Does nothing if this isn't Terminal.app. Backgrounded: a slow or denied Automation prompt
# never holds up the install, and can't make the script fail under "set -e".
tab() {
  osascript -e "
    if application \"Terminal\" is running then
      tell application \"Terminal\"
        repeat with w in windows
          repeat with t in tabs of w
            if tty of t is \"$tty\" then $1
          end repeat
        end repeat
      end tell
    end if" >/dev/null 2>&1 &
}

# Shared renders need the same Blender on every computer. A Blender that is already here is never replaced.
install_blender() {
  local app="/Applications/Blender.app" part="/Applications/.Blender.partial" as=""
  if [ "$(uname -m)" != "arm64" ]; then
    echo "Blender 5.0.1 is not made for Intel Macs, so it was skipped."
    return 0
  fi
  if [ -e "$app" ]; then
    case "$("$app/Contents/MacOS/Blender" --version 2>/dev/null)" in
      *"Blender 5.0.1"*) echo "Blender 5.0.1 is already installed." ;;
      *) echo "The Blender already on this Mac was left alone. Shared renders need Blender 5.0.1." ;;
    esac
    return 0
  fi
  [ -w /Applications ] || as="sudo -n"
  echo "Downloading Blender so this Mac can help with renders. It is large and can take a while..."
  curl -fSL "https://download.blender.org/release/Blender5.0/blender-5.0.1-macos-arm64.dmg" -o "$work/blender.dmg" &&
    [ "$(shasum -a 256 "$work/blender.dmg" | cut -d ' ' -f 1)" = "102a81ddee5346c96339c6a529069a2d52df05f330eb9bfd431c8dd79fb4afb6" ] &&
    hdiutil attach "$work/blender.dmg" -nobrowse -readonly -quiet -mountpoint "$work/blender" &&
    $as rm -rf "$part" &&
    $as cp -R "$work/blender/Blender.app" "$part" &&
    [ ! -e "$app" ] &&
    $as mv "$part" "$app" &&
    echo "Blender 5.0.1 is installed." &&
    return 0
  $as rm -rf "$part"
  return 1
}

main() {
  set -e
  [ "$(uname)" = "Darwin" ] || fail "This installer is for Macs. See the README for Windows."
  blender=""
  if [ "$3" = "--blender" ]; then blender=1; set -- "$1" "$2" "$4"; fi
  server="$1" code="$2" name="${3:-$(scutil --get ComputerName 2>/dev/null || hostname -s)}"
  case "$server" in https://*) ;; *) fail "Use the install command printed by your Help Agent server." ;; esac
  [[ "$server$code" =~ ^[A-Za-z0-9:/._-]+$ && -n "$code" ]] || fail "That server address or code is not valid."

  tty="/dev/$(ps -o tty= -p $$ | tr -d ' ')"
  tab 'set visible of w to false'

  repo="https://github.com/petelarper/HelpAgent"
  work="$(mktemp -d)"
  # a failed install brings the window back, so the message is seen
  trap '[ $? -eq 0 ] || tab "set visible of w to true"; for m in mnt blender; do hdiutil detach "$work/$m" -quiet -force >/dev/null 2>&1 || true; done; rm -rf "$work"' EXIT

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
    done
    # Lets your helper's Control screen sign in on its own. shortcut: only escapes \ and ", so a
    # password with other quoting or control characters is sent wrong; this install step still
    # succeeds either way, since a bad value just makes the console ask for the password itself.
    esc="$(printf '%s' "$pw" | sed 's/\\/\\\\/g; s/"/\\"/g')"
    curl -fsS -H "Authorization: Bearer $token" --data "{\"password\": \"$esc\"}" "$server/api/secret" >/dev/null 2>&1 || true
    unset pw esc
  fi

  sudo launchctl enable system/com.openssh.sshd
  sudo launchctl bootstrap system /System/Library/LaunchDaemons/ssh.plist 2>/dev/null || true

  nc -z 127.0.0.1 22 || echo "Remote Login did not start. Turn it on in System Settings, General, Sharing."

  echo "Turning on Screen Sharing so your helper can see and control this Mac when you need help."
  sudo launchctl enable system/com.apple.screensharing || true
  sudo launchctl bootstrap system /System/Library/LaunchDaemons/com.apple.screensharing.plist 2>/dev/null || true
  nc -z 127.0.0.1 5900 || echo "Screen Sharing did not start. Turn it on in System Settings, General, Sharing."
  sleep 1
  launchctl bootstrap "$job" "$plist"
  echo "Installed. Help Agent is running in the background."
  if [ -n "$blender" ]; then
    install_blender </dev/null ||
      echo "Blender could not be installed, so this Mac cannot help with renders yet. Help Agent is working fine."
  fi
  sleep 2   # time to read the message above before the tab closes
  # AppleScript can only close whole windows, so one with other tabs is left open
  tab 'if (count of tabs of w) > 1 then set visible of w to true'
  tab 'if (count of tabs of w) is 1 then close w'
}

main "$@"
