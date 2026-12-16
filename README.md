# Help Agent

A silent background app for a relative's Mac and Windows PC that reports their health to your own server. You see them all in a password-protected admin console and can open a shell. The computers cannot see each other.

## 1. Set up the server (Ubuntu VM, once)
```bash
git clone https://github.com/petelarper/HelpAgent && cd HelpAgent
sudo bash server/setup.sh            # or: sudo bash server/setup.sh help.example.com
```
It works alongside an existing nginx, and otherwise installs Caddy. Without a domain it uses `<your-ip>.sslip.io` with a free HTTPS certificate. In the Oracle console, also allow TCP 80 and 443 in the VCN security list. Save the admin password it prints.

To update the server later: `git pull && sudo bash server/setup.sh`.

## 2. Add each computer
```bash
sudo helpagent-server add "Grandma Mac"
```
It prints a one-line install command (one for Mac, one for Windows) containing that computer's secret token. Run it on that computer. The app has no window; it starts at login, restarts if it stops, and checks for updates when opened and every 6 hours. It runs only while someone is logged in and the computer is awake.

Router, printer and other gear, pinged by one of her computers:
```bash
sudo helpagent-server gear "Grandma Mac" Router 192.168.1.1
```

Other commands: `sudo helpagent-server remove NAME`, `sudo helpagent-server password`.

## 3. Shell access
Each computer keeps an outgoing SSH connection to the VM. Turn on its SSH server, with her knowledge:

- **Mac:** System Settings → General → Sharing → Remote Login.
- **Windows** (PowerShell as administrator):
  ```powershell
  Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
  Set-Service sshd -StartupType Automatic; Start-Service sshd
  ```

Then copy the command from the console, replacing `YOUR_VM_LOGIN` (usually `ubuntu`). You still sign in with a login on her computer.

## Security
- A computer's token can only send its own report and fetch its own tunnel key.
- That key can only open its own port on the VM, bound to the VM itself: no shell, no reaching other computers.
- Treat the VM and this repo as keys to her computers. Anyone who can push here can run code on them, so use two-factor authentication.

## Uninstall
- **Mac:** `launchctl bootout gui/$(id -u)/local.helpagent; rm ~/Library/LaunchAgents/local.helpagent.plist`, then delete `HelpAgent.app`.
- **Windows:** `Unregister-ScheduledTask HelpAgent -Confirm:$false; Stop-Process -Name HelpAgent; Remove-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Run HelpAgent`, then delete `%LOCALAPPDATA%\Programs\HelpAgent`.

## Releasing an update
Raise `version.txt` and push to `main`. Computers update themselves, and Actions publishes the DMG and EXE. If Actions does not start, use **Run workflow**. Changes to `launcher.py`, or new Python imports, need a reinstall.
