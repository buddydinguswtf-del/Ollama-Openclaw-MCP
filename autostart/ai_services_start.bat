@echo off
rem AI services autostart: PC agent + OpenClaw gateway (Ollama has its own Startup shortcut)
timeout /t 10 /nobreak >nul
netstat -ano | findstr ":8765" | findstr LISTENING >nul || start "PC Agent" /min python "%USERPROFILE%\pc_agent.py"
netstat -ano | findstr ":18789" | findstr LISTENING >nul || start "OpenClaw Gateway" /min cmd /c "%USERPROFILE%\.openclaw\gateway.cmd"

powershell -NoProfile -Command "if (-not (Get-NetTCPConnection -LocalPort 8766 -State Listen -ErrorAction SilentlyContinue)) { Start-Process $env:USERPROFILE\npu\venv\Scripts\python.exe -ArgumentList $env:USERPROFILE\npu_agent.py -WindowStyle Hidden }"

netstat -ano | findstr ":11434" | findstr LISTENING >nul || start "Ollama Serve" /min "%USERPROFILE%\AppData\Local\Programs\Ollama\ollama.exe" serve

powershell -NoProfile -Command "if (-not (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'ollama_widget' })) { Start-Process pythonw -ArgumentList $env:USERPROFILE\ollama_widget.py }"

