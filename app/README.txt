Nasdaq Dashboard desktop app (Electron)
===================================

Most people should install the app from the Releases page on GitHub instead.
This folder is the app's source.

Run it from source
  1. Install Node.js (nodejs.org) and Python 3.10 or newer (python.org).
  2. Open a terminal in this folder and run:  npm install
  3. Then run:  npm start

What it does
- Starts the Yahoo proxy (port 3002) in the background. No black windows.
  The Alpaca, Webull and Schwab helpers start too and wait until you connect.
- Opens the dashboard in its own window and remembers the window size.
- Web links open in your normal browser.
- The installed app updates itself from GitHub: dashboard pages when it opens,
  bigger updates in the background, installed when you close it.
- Closing the window stops the helpers the app started.

Handy keys
- F5 or Ctrl+R: reload.   Alt: show the menu bar.   Ctrl + / Ctrl - / Ctrl 0: zoom.

Logs
- Installed app: %APPDATA%\NQ-Dashboard\logs\yahoo.log
- Installed on a Mac: ~/Library/Application Support/NQ-Dashboard/logs/yahoo.log
- From source: app\logs\yahoo.log

Build the installer yourself
  Put Python's "embeddable package" (python.org, Windows, 64-bit) unzipped in
  build\python at the top of the repository, then in this folder run:  npm run dist
