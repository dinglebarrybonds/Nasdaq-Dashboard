# NQ Dashboard

A tool for market prep and intraday monitoring focused on the Nasdaq 100.

Made by Dinglebarrybonds. Free to use. This is not investment advice.

## What's in it

- **Morning brief**: today's economic calendar with results and a bullish / neutral / bearish rating for each release, a short market overview, the main stories, and top news. It updates several times each weekday morning (about 5:30, 8:35, 9:46, 10:01 and 11:31 AM ET).
- **Economy and earnings**: the latest data releases, this week's economic calendar, recent earnings with takeaways, and this week's earnings calendar.
- **Breadth**: how many Nasdaq-100 stocks are above their 20, 50 and 200-day averages, with a 90-day history.
- **Leaders and laggards**: advancers and decliners plus a heat map.
- **Charts**: intraday and key-level charts for SPY, QQQ, IWM, DIA and the largest stocks.
- **Alerts and event pop-ups**: a pop-up one minute before each economic release.

Prices come from Yahoo Finance and are delayed about 10 to 15 minutes. You don't need an account or a key.

## Install (Windows)

1. Open the **Releases** page of this repository and download `NQ-Dashboard-Setup-<version>.exe`.
2. Run it. Windows may show "Windows protected your PC" because the app is not code-signed. Click **More info**, then **Run anyway**.
3. The app installs for your user only and opens. Use the **NQ Dashboard** shortcut after that.

Everything it needs, including Python, is inside the app.

## Updates

- The app checks this repository for new dashboard pages when it starts and every 6 hours. When there is one, a bar shows **Update available** with **Update now** and **Later**. Update now takes a few seconds and doesn't need a reinstall.
- For a rare bigger update, the bar links to the new download on the Releases page.

## Run from source (Windows, Mac or Linux)

You need Python 3.10 or newer.

- Windows: double-click `Start Dashboard.bat`. It starts the Yahoo proxy and opens the dashboard in your browser.
- Mac or Linux: run `sh yahoo-proxy/start-yahoo.sh`, then open `ndx-breadth-dashboard.html` in your browser.

To run the desktop app from source, see `app/README.txt`.

## Add your own live data (optional)

Yahoo data is delayed. If you have a Webull OpenAPI account, you can get real-time prices when running from source:

1. Get an App Key and App Secret at developer.webull.com.
2. Double-click `webull-proxy/start-webull.bat`. Notepad opens `config.json`. Type your App Key and App Secret over the placeholders, save, and run `start-webull.bat` again.
3. In the dashboard, choose **Source: Webull**.

Your keys stay in `webull-proxy/config.json` on your computer. Never share that file or paste your keys anywhere. This repository's `.gitignore` keeps it out of Git.

Guides for Alpaca and Schwab are planned.

## Privacy

The dashboard runs on your computer. It downloads prices from Yahoo Finance, the morning brief from the public `dinglebarrybonds/morning-brief` repository, and updates from this repository. It doesn't send your data anywhere.
