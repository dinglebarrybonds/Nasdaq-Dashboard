@echo off
title Alpaca proxy (leave this window open)
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (py -3 server.py --open) else (python server.py --open)
echo.
echo The Alpaca proxy stopped.
pause
