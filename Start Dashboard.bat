@echo off
rem Starts the data proxies in their own windows, then opens the dashboard (the morning brief is built in).
cd /d "%~dp0"
start "Yahoo proxy (leave open)" cmd /c "yahoo-proxy\start-yahoo.bat"
if exist "webull-proxy\config.json" start "Webull proxy (leave open)" cmd /c "webull-proxy\start-webull.bat"
timeout /t 4 /nobreak >nul
start "" "%~dp0ndx-breadth-dashboard.html"
