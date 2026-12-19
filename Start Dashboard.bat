@echo off
rem Starts the data proxies in their own windows, then opens the dashboard (the morning brief is built in).
cd /d "%~dp0"
start "Yahoo proxy (leave open)" cmd /c "yahoo-proxy\start-yahoo.bat"
if exist "%USERPROFILE%\.nq-dashboard\alpaca.dat" start "Alpaca proxy (leave open)" /min cmd /c "alpaca-proxy\start-alpaca.bat"
set "WB="
if exist "webull-proxy\config.json" set WB=1
if exist "%USERPROFILE%\.nq-dashboard\webull.dat" set WB=1
if defined WB start "Webull proxy (leave open)" /min cmd /c "webull-proxy\start-webull.bat"
if exist "%USERPROFILE%\.nq-dashboard\schwab.dat" start "Schwab proxy (leave open)" /min cmd /c "schwab-proxy\start-schwab.bat"
timeout /t 4 /nobreak >nul
start "" "%~dp0ndx-breadth-dashboard.html"
