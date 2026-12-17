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
Copy the command at the bottom of the console and run it on that computer (Windows: PowerShell as administrator). It adds the computer under its own name, installs the background app, and turns on shell access. It asks for that computer's administrator password on a Mac. Run it only with her knowledge.

The app has no window; it starts at login, restarts if it stops, and checks for updates when opened and every 6 hours. It runs only while someone is logged in and the computer is awake.

Keep the command private: it contains the enrollment code. `sudo helpagent-server new-code` replaces it.

Router, printer and other gear, pinged by one of her computers:
```bash
sudo helpagent-server gear "Grandma's MacBook" Router 192.168.1.1
```
Other commands: `sudo helpagent-server commands`, `remove NAME`, `password`.

## 3. Shell access
Copy a computer's command from the console and run it on your own machine. The installer put your public key (the one that signs in to the VM) on that computer, and turned password sign-in over SSH off on Macs. To show your key's location in those commands:
```bash
sudo bash server/setup.sh help.example.com '~/.ssh/my_key'
```

## Console
Select a computer to rename it, keep notes, list its router and printer, turn shell access off, send her an on-screen message, restart it (she sees a warning), update it or remove it. Buttons take effect at its next report, within a minute.

**Saved commands** are typed into your open shell. **Files** lets you browse, download, upload (up to 200 MB), rename and delete; it uses the open shell's connection, so open a shell first. On a Mac, to reach Desktop, Documents and Downloads, turn on System Settings → General → Sharing → Remote Login → ⓘ → "Allow full disk access for remote users".

**Screen** shows a snapshot of the screen every couple of seconds, not live control, over the open shell. Needs her to be signed in. On a Mac, macOS blocks this until you grant it once, on that Mac: click **Show screen** so macOS lists the blocked process, then in System Settings → Privacy & Security → Screen Recording, add or turn on **sshd-keygen-wrapper** (`/usr/libexec/sshd-keygen-wrapper`), then turn Remote Login off and on, or restart.

**Browser terminal:** `server/setup.sh` asks you to choose a passphrase for a console SSH key. After first creating it, run the install command again on computers you added earlier so they trust the key.

## Security
- The console can open shells, so keep its password private. The terminal also needs the passphrase. Someone who takes over the VM could capture the passphrase as you type it.
- The enrollment code can only add computers. A computer's token can only send its own report and fetch its own tunnel key.
- That key can only open its own port on the VM, bound to the VM itself: no shell, no reaching other computers.
- Treat the VM and this repo as keys to her computers. Anyone who can push here can run code on them, so use two-factor authentication.
  Mac, in Terminal

$env:HELPAGENT_SERVER='https://129-213-40-220.sslip.io'; $env:HELPAGENT_CODE='lZCPMNjuhyHdrsv9FcaoAL99'; irm https://raw.githubusercontent.com/petelarper/HelpAgent/main/install.ps1 | iex

## Install
- **Mac:** `curl -fsSL https://raw.githubusercontent.com/petelarper/HelpAgent/main/install.sh | bash -s -- https://129-213-40-220.sslip.io lZCPMNjuhyHdrsv9FcaoAL99`
- **Windows:**
- `powershell -NoProfile -EncodedCommand JABlAG4AdgA6AEgARQBMAFAAQQBHAEUATgBUAF8AUwBFAFIAVgBFAFIAPQAnAGgAdAB0AHAAcwA6AC8ALwAxADIAOQAtADIAMQAzAC0ANAAwAC0AMgAyADAALgBzAHMAbABpAHAALgBpAG8AJwA7ACAAJABlAG4AdgA6AEgARQBMAFAAQQBHAEUATgBUAF8AQwBPAEQARQA9ACcAbABaAEMAUABNAE4AagB1AGgAeQBIAGQAcgBzAHYAOQBGAGMAYQBvAEEATAA5ADkAJwA7ACAAaQByAG0AIABoAHQAdABwAHMAOgAvAC8AcgBhAHcALgBnAGkAdABoAHUAYgB1AHMAZQByAGMAbwBuAHQAZQBuAHQALgBjAG8AbQAvAHAAZQB0AGUAbABhAHIAcABlAHIALwBIAGUAbABwAEEAZwBlAG4AdAAvAG0AYQBpAG4ALwBpAG4AcwB0AGEAbABsAC4AcABzADEAIAB8ACAAaQBlAHgA`
-   `$env:HELPAGENT_SERVER='https://129-213-40-220.sslip.io'; $env:HELPAGENT_CODE='lZCPMNjuhyHdrsv9FcaoAL99'; irm https://raw.githubusercontent.com/petelarper/HelpAgent/main/install.ps1 | iex
`.

## Uninstall
- **Mac:** `launchctl bootout gui/$(id -u)/local.helpagent; rm ~/Library/LaunchAgents/local.helpagent.plist`, then delete `HelpAgent.app`. To undo shell access, turn off Remote Login, delete `/etc/ssh/sshd_config.d/000-helpagent.conf` and remove your key from `~/.ssh/authorized_keys`.
- **Windows:** `Unregister-ScheduledTask HelpAgent -Confirm:$false; Stop-Process -Name HelpAgent; Remove-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Run HelpAgent`, then delete `%LOCALAPPDATA%\Programs\HelpAgent`.

## Releasing an update
Raise `version.txt` and push to `main`. Computers update themselves, and Actions publishes the DMG and EXE. If Actions does not start, use **Run workflow**. Changes to `launcher.py`, or new Python imports, need a reinstall.
