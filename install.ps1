# Installs Help Agent on Windows and keeps it running in the background.
& {
  $ErrorActionPreference = 'Stop'
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  $server = $env:HELPAGENT_SERVER
  $code = $env:HELPAGENT_CODE
  if ($server -notlike 'https://*' -or -not $code) { throw 'Copy the install command from your Help Agent console.' }
  $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')
  if (-not $isAdmin) { throw 'Right-click PowerShell, choose Run as administrator, and run the command again.' }

  # Keep this computer's identity if it is already enrolled
  $data = Join-Path $env:LOCALAPPDATA 'HelpAgent'
  New-Item -ItemType Directory -Force $data | Out-Null
  $config = Join-Path $data 'config.json'
  $enrolled = $false
  try {
    $old = Get-Content $config -Raw | ConvertFrom-Json
    if ($old.server -eq $server) {
      Invoke-RestMethod "$server/api/keys" -Headers @{ Authorization = "Bearer $($old.token)" } | Out-Null
      $enrolled = $true
    }
  } catch {}
  if (-not $enrolled) {
    $reply = Invoke-RestMethod -Method Post "$server/api/enroll" -Headers @{ Authorization = "Bearer $code" } -ContentType 'application/json' -Body (@{ name = $env:COMPUTERNAME } | ConvertTo-Json)
    @{ server = $server; token = $reply.token } | ConvertTo-Json | Set-Content -Encoding ascii $config
  }

  Write-Host 'Turning on remote shell access for your helper (this can take a few minutes)...'
  if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
    Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0 | Out-Null
  }
  Set-Service sshd -StartupType Automatic
  Start-Service sshd
  # Only the tunnel needs it, so nothing else on the network can reach it
  Disable-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue
  $token = (Get-Content $config -Raw | ConvertFrom-Json).token
  $keys = (Invoke-RestMethod "$server/api/keys" -Headers @{ Authorization = "Bearer $token" }).admin_keys -split "`n"
  if ($keys) {
    # Windows reads a different file for administrator accounts
    $shared = Join-Path $env:ProgramData 'ssh\administrators_authorized_keys'
    New-Item -ItemType Directory -Force "$env:USERPROFILE\.ssh" | Out-Null
    foreach ($file in @($shared, "$env:USERPROFILE\.ssh\authorized_keys")) {
      $have = @(Get-Content $file -ErrorAction SilentlyContinue)
      foreach ($key in $keys) { if ($key -and $have -notcontains $key) { Add-Content -Encoding ascii $file "`n$key" } }
    }
    icacls $shared /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
  }
  $dir = Join-Path $env:LOCALAPPDATA 'Programs\HelpAgent'
  $exe = Join-Path $dir 'HelpAgent.exe'
  New-Item -ItemType Directory -Force $dir | Out-Null

  Write-Host 'Downloading Help Agent...'
  Invoke-WebRequest -UseBasicParsing 'https://github.com/petelarper/HelpAgent/releases/latest/download/HelpAgent.exe' -OutFile "$exe.new"
  Unregister-ScheduledTask -TaskName HelpAgent -Confirm:$false -ErrorAction SilentlyContinue
  Get-Process HelpAgent -ErrorAction SilentlyContinue | Stop-Process -Force
  Start-Sleep -Seconds 2
  Move-Item -Force "$exe.new" $exe

  # Every 5 minutes, start it if it has stopped (a second copy exits straight away)
  $action = New-ScheduledTaskAction -Execute $exe -Argument '--background'
  $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
  $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero)
  Register-ScheduledTask -TaskName HelpAgent -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
  Start-ScheduledTask -TaskName HelpAgent
  Write-Host 'Installed. Help Agent is running in the background.'
}
