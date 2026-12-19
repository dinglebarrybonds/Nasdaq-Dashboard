YAHOO PROXY - what it is and how to use it
==========================================

The dashboard runs in your browser, and browsers aren't allowed to read
Yahoo Finance's data directly. This little program runs on your own computer,
fetches the data from Yahoo, and hands it to the dashboard.

START IT
  Windows: double-click start-yahoo.bat. A black window opens.
  Mac/Linux: run  sh start-yahoo.sh
  LEAVE THAT WINDOW OPEN while you use the dashboard. Close it to stop.

CHECK IT
  Open http://localhost:3002/api/health in your browser. You should see {"ok": true ...}.

WHAT YOU'LL SEE IN THE WINDOW
  One short line per request, for example:  history   NVDA  ok  220ms
  A line starting with FAILED means Yahoo didn't answer for that symbol.

DATA
  Yahoo data is free and delayed about 10-15 minutes.
  Daily history is saved in the cache\ folder so restarts are fast.

SETTINGS (config.json)
  "feeds"     - the news RSS feeds. Add or remove lines.
  "sentiment" - the Stocktwits symbols for the Sentiment section.
  Restart the proxy after editing.

No pip installs, no accounts, no API keys. Needs Python 3.10 or newer.
