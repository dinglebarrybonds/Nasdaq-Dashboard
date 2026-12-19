@echo off
title Yahoo proxy (leave this window open)
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 server.py
) else (
  python server.py
)
echo.
echo The proxy stopped. If you see an error above, copy it to Claude.
pause
