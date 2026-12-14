@echo off
setlocal EnableExtensions

set "CLIPCAT_ROOT=%~dp0"
if "%CLIPCAT_ROOT:~-1%"=="\" set "CLIPCAT_ROOT=%CLIPCAT_ROOT:~0,-1%"

echo ============================================================
echo   ClipCat AI - Stopping All Project Servers ^& Ports
echo ============================================================
echo.

powershell -NoProfile -NonInteractive -InputFormat None -ExecutionPolicy Bypass -Command "$ErrorActionPreference='SilentlyContinue'; $root=$env:CLIPCAT_ROOT; $esc=[Regex]::Escape($root); Write-Host '[1/2] Stopping listeners on ports 8000 (Backend) and 3000 (Frontend)...'; $pids=@(); foreach($line in (netstat -ano)){ if($line -match '^\s*TCP\s+\S+:(8000|3000)\s+\S+\s+LISTENING\s+(\d+)\s*$'){ $p=[int]$matches[2]; if($p -gt 0 -and $pids -notcontains $p){ $pids+=$p } } }; foreach($p in $pids){ Write-Host ('  - Terminating PID ' + $p + ' listening on project port'); & taskkill /F /T /PID $p | Out-Null }; if($pids.Count -gt 0){ Start-Sleep -Milliseconds 300 }; Write-Host '[2/2] Cleaning up remaining ClipCat AI server, desktop, and FFmpeg processes...'; $self=$null; try{$self=Get-CimInstance Win32_Process -Filter ('ProcessId=' + $PID) -ErrorAction Stop}catch{}; $ppid=if($self){[int]$self.ParentProcessId}else{0}; $wmi=$null; try{$wmi=Get-CimInstance Win32_Process -ErrorAction Stop}catch{}; if($wmi){ $targets=$wmi | Where-Object { $_.ProcessId -ne $PID -and $_.ProcessId -ne $ppid -and $_.Name -match '^(python|pythonw|uvicorn|node|pnpm|npm|electron|ffmpeg|ffprobe|cmd).*\.exe$' -and ( ($_.CommandLine -and ($_.CommandLine -match $esc -or $_.CommandLine -match 'viralcut\.api\.app' -or $_.CommandLine -match 'ClipCat AI - (Backend|Frontend)')) -or ($_.ExecutablePath -and $_.ExecutablePath -match $esc) ) }; foreach($t in $targets){ if($t.Name -match '^cmd\.exe$' -and $t.CommandLine -match 'stop_clipcat'){ continue }; Write-Host ('  - Stopping ' + $t.Name + ' (PID ' + $t.ProcessId + ')'); Stop-Process -Id $t.ProcessId -Force -ErrorAction SilentlyContinue } } else { Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Id -ne $PID -and $_.Id -ne $ppid -and ( ($_.Path -and $_.Path -like ($root + '*')) -or ($_.MainWindowTitle -and $_.MainWindowTitle -match 'ClipCat AI - (Backend|Frontend)') ) } | ForEach-Object { Write-Host ('  - Stopping ' + $_.ProcessName + ' (PID ' + $_.Id + ')'); Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue } }; Write-Host ''; $open=@(); foreach($line in (netstat -ano)){ if($line -match '^\s*TCP\s+\S+:(8000|3000)\s+\S+\s+LISTENING\s+\d+'){ $pt=$matches[1]; if($open -notcontains $pt){ $open+=$pt } } }; if($open.Count -gt 0){ Write-Host ('[WARN] Port(s) ' + ($open -join ', ') + ' still listening. Try running stop_clipcat.bat as Administrator.'); exit 1 } else { Write-Host '[OK] All ClipCat AI servers and ports (8000, 3000) are stopped cleanly.' }" < nul

set "EXIT_CODE=%ERRORLEVEL%"
echo.
exit /b %EXIT_CODE%
