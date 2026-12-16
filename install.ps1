# Installs Help Agent on Windows and keeps it running in the background.
& {
  $ErrorActionPreference = 'Stop'
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
  $server = $env:HELPAGENT_SERVER
  $token = $env:HELPAGENT_TOKEN
  if ($server -notlike 'https://*' -or -not $token) { throw 'Use the install command printed by your Help Agent server.' }
  $data = Join-Path $env:LOCALAPPDATA 'HelpAgent'
  New-Item -ItemType Directory -Force $data | Out-Null
  @{ server = $server; token = $token } | ConvertTo-Json | Set-Content -Encoding ascii (Join-Path $data 'config.json')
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
