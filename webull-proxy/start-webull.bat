@echo off
title Webull proxy (leave this window open)
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 -c "import webull" 2>nul || py -3 -m pip install --disable-pip-version-check webull-openapi-python-sdk
  py -3 server.py --open
) else (
  python -c "import webull" 2>nul || python -m pip install --disable-pip-version-check webull-openapi-python-sdk
  python server.py --open
)
echo.
echo The Webull proxy stopped. If you see an error above, copy it to Claude (never your keys).
pause
