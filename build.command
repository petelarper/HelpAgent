#!/bin/bash
# Builds HelpAgent.app and HelpAgent.dmg on your Mac.
set -e
cd "$(dirname "$0")"
"${PYTHON:-python3}" -m venv .buildvenv
./.buildvenv/bin/pip install -q --upgrade pip
./.buildvenv/bin/pip install -q pyinstaller certifi
./.buildvenv/bin/pyinstaller --noconfirm --windowed --name HelpAgent --specpath build \
  --add-data "$PWD/version.txt:." --hidden-import certifi --collect-data certifi \
  --osx-bundle-identifier local.helpagent --paths "$PWD" --log-level WARN launcher.py
plutil -insert LSUIElement -bool true dist/HelpAgent.app/Contents/Info.plist
codesign --force --deep --sign - dist/HelpAgent.app
OK="$HOME/Library/Application Support/HelpAgent/selftest.ok"
rm -f "$OK"
dist/HelpAgent.app/Contents/MacOS/HelpAgent --selftest || true
test -f "$OK" || { echo "The app built but failed its check."; exit 1; }
rm -rf build/dmg HelpAgent.dmg && mkdir -p build/dmg
cp -R dist/HelpAgent.app build/dmg/
ln -s /Applications build/dmg/Applications
hdiutil create -volname HelpAgent -srcfolder build/dmg -ov -format UDZO HelpAgent.dmg
