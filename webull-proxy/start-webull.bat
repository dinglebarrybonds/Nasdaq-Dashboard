@echo off
title Webull proxy (leave this window open)
cd /d "%~dp0"
if not exist config.json (
  copy config.example.json config.json >nul
  echo.
  echo  First-time setup: Notepad will open config.json.
  echo  Replace the two PUT_YOUR_... placeholders with your Webull App Key and App Secret,
  echo  save the file, close Notepad, then run start-webull.bat again.
  echo.
  notepad config.json
  pause
  exit /b
)
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 -c "import webull" 2>nul || py -3 -m pip install --disable-pip-version-check webull-openapi-python-sdk
  py -3 server.py
) else (
  python -c "import webull" 2>nul || python -m pip install --disable-pip-version-check webull-openapi-python-sdk
  python server.py
)
echo.
echo The Webull proxy stopped. If you see an error above, copy it to Claude (never your keys).
pause
