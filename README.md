# Help Agent

Live health summaries of a relative's Mac and Windows PC: online status, storage, battery, updates, security and problems in plain English.

## Install (one line)
**Mac**, in Terminal:
```bash
curl -fsSL https://raw.githubusercontent.com/petelarper/HelpAgent/main/install.sh | bash
```
**Windows**, in PowerShell:
```powershell
irm https://raw.githubusercontent.com/petelarper/HelpAgent/main/install.ps1 | iex
```
Either one installs the app, starts it in the background and opens the status page. It starts again at login, comes back if it stops, and checks for a new version every time it opens and every 6 hours. If the firewall asks, allow it.

It runs while someone is logged in, and not while the computer is asleep.

You can also download `HelpAgent.dmg` or `HelpAgent.exe` from [the latest release](https://github.com/petelarper/HelpAgent/releases/latest). These are unsigned, so macOS or Windows will warn you the first time.

## Uninstall
- **Mac:** `launchctl bootout gui/$(id -u)/local.helpagent; rm ~/Library/LaunchAgents/local.helpagent.plist`, then delete `HelpAgent.app`.
- **Windows:** `Unregister-ScheduledTask HelpAgent -Confirm:$false; Stop-Process -Name HelpAgent; Remove-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Run HelpAgent`, then delete `%LOCALAPPDATA%\Programs\HelpAgent`.

## See her computers from yours
1. Install [Tailscale](https://tailscale.com) on your computer and hers, in the same tailnet.
2. On each of hers, open `config.json` and copy the `key`.
3. Run Help Agent on your computer and add them to your `config.json`, then open http://127.0.0.1:8766.

`config.json` is in `~/Library/Application Support/HelpAgent/` (Mac) or `%LOCALAPPDATA%\HelpAgent\` (Windows).

```json
{
  "name": "My Mac",
  "key": "(leave as it is)",
  "gear": [],
  "devices": [
    {"name": "Grandma's Mac", "url": "http://100.x.y.z:8766", "key": "her Mac's key", "ssh": "username@100.x.y.z"}
  ]
}
```

## Router, printer, TV, iPhone
Add them to `gear` in **her** computer's `config.json`; each is pinged: `{"name": "Router", "host": "192.168.1.1"}`.
A sleeping iPhone often does not answer. Its battery and storage are not read.

## Shell access
Uses the SSH built into each system, over Tailscale. Turn it on with her knowledge.

- **Mac:** System Settings → General → Sharing → Remote Login, limited to your chosen user.
- **Windows** (PowerShell as administrator):
  ```powershell
  Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
  Set-Service sshd -StartupType Automatic; Start-Service sshd
  ```

Do not forward port 22 on her router; Tailscale is enough.

## Releasing an update
Commit your change, raise the number in `version.txt`, push to `main`. Running copies update themselves, and Actions publishes the DMG and EXE.
Changes to `launcher.py`, or new Python imports, need a reinstall from the release.

**Whoever can push to this repo can run code on her computers.** Turn on two-factor authentication, and never commit `config.json`.
