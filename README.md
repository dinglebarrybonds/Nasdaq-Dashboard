# Nasdaq Dashboard

A tool for market prep and intraday monitoring focused on the Nasdaq 100.

Made by Dinglebarrybonds. Free to use. This is not investment advice.

## What's in it

- **Morning brief**: one calendar with this week's economic events and earnings, today's releases with results and a bullish / neutral / bearish rating for each release, a quick "what to watch today" prep, and the main stories with the day's top headlines inside the topic they belong to (click a headline to read it). It updates several times each weekday.
- **Economy and earnings**: the key reports (inflation, jobs, jobless claims, retail sales, GDP and the ISM surveys; click one for what happened, why it matters and how it has moved over the past year), and one list of this quarter's large earnings reports (results, estimates and stock move); click a company for the full takeaways.
- **Breadth**: how many Nasdaq-100 stocks are above their 20, 50 and 200-day averages, with a 90-day history, and how many are above the previous day's high, below its low, or inside the range. It also shows where the index futures (NQ, ES, RTY, YM), gold, oil, the 10-year note, VIX futures and the dollar index sit against the same averages.
- **Leaders and laggards**: advancers and decliners plus a heat map.
- **Levels**: add your own tickers and customize it the way you like. It starts with charts for SPY, QQQ, IWM, DIA, VIX and the 12 biggest Nasdaq-100 companies by index weight (checked once a day), from 1 minute to weekly. Show them 1 to 4 wide, fit them all on the screen, or switch to Single for one big chart. Click the ticker on any chart to change it to another one, type any US stock or ETF ticker to add its chart, or click the × on a chart to remove it. Click a chart to add your own levels. They alert automatically when price hits them (check **pop up alerts** at the top to get a pop-up too).
- **Alerts and event pop-ups**: an alert when SPY, QQQ, IWM, DIA or a big Nasdaq-100 stock touches the previous day's high or low, or a 2-minute candle closes beyond it. SPY, QQQ, IWM and DIA also alert when a 2-minute candle closes across its 20, 50 or 200 moving average. Plus a pop-up one minute before each economic release.

It works right away with Yahoo Finance prices, which are delayed about 10 to 15 minutes. The strip at the top (Nasdaq-100, S&P 500, chip stocks, IWM, DIA, VIX, 10-year yield, dollar index, gold, Bitcoin) is real-time for everyone. You don't need an account or a key. For live prices, connect a **free Alpaca account (recommended)**, or your own Webull or Charles Schwab account.

## Install (Windows)

1. Open the **Releases** page of this repository and download `Nasdaq-Dashboard-Setup-<version>.exe`.
2. Run it. Windows may show "Windows protected your PC" because the app is not code-signed. Click **More info**, then **Run anyway**.
3. The app installs for your user only and opens. Use the **Nasdaq Dashboard** shortcut after that.

Everything it needs, including Python, is inside the app.

## Install (Mac)

Needs macOS 13 (Ventura) or newer.

1. Open the **Releases** page of this repository and download the file for your Mac:
   - Apple chip (M1 or newer): `Nasdaq-Dashboard-Mac-arm64-<version>.dmg`
   - Intel: `Nasdaq-Dashboard-Mac-x64-<version>.dmg`

   Not sure which one you have? Click the Apple menu, then **About This Mac**. It says either "Chip: Apple M..." or "Processor: Intel".
2. Open the file and drag **Nasdaq Dashboard** into **Applications**.
3. Open it from Applications. The first time, your Mac says it can't verify the app, because the app doesn't have a paid Apple signature. Click **Done** (not Move to Trash).
4. Open **System Settings**, then **Privacy & Security**, and scroll down to Security. Click **Open Anyway** next to Nasdaq Dashboard and confirm with your password. You only do this once for each version you install.

## Updates

On Windows the app keeps itself up to date and you don't have to click anything. On a Mac the dashboard updates itself the same way, and only the rare bigger app update is a download.

- **Dashboard changes** are downloaded from this repository when the app opens, and every hour after that. If the app is already open, the new version shows once the computer is idle and the market is closed, or the next time you open it.
- **Bigger app updates (Windows)** download in the background and install when you close the app. A bar at the top tells you when one is ready. Click **Restart now** if you don't want to wait.
- **Bigger app updates (Mac)**: a bar at the top tells you when one is out. Click **Download**, then drag the new version into Applications to replace the old one. Your settings stay.
- Every automatic download is checked before it's used.
- Windows version 1.2.0 and older can't install app updates by themselves. Download the newest installer once from the Releases page.

## Run from source (Windows, Mac or Linux)

You need Python 3.10 or newer.

- Windows: double-click `Start Dashboard.bat`. It starts the Yahoo proxy and opens the dashboard in your browser.
- Mac or Linux: run `sh yahoo-proxy/start-yahoo.sh`, then open `ndx-breadth-dashboard.html` in your browser.

To run the desktop app from source, see `app/README.txt`.

## Connect live data (optional)

Click **Connect live data** at the top of the dashboard, or pick a live source in the list next to it. A setup page on your own computer walks you through it.

### Alpaca (recommended, easiest)

Free, and ready in a few minutes. No approval wait and no weekly sign-in.

1. Sign up at [app.alpaca.markets](https://app.alpaca.markets/signup). The free paper (practice) account is enough, and its key can't touch real money.
2. On the Alpaca **Home** page, generate an API key. Copy the key and the secret right away, because the secret is shown only once.
3. In the dashboard, click **Connect live data**, then **Set up** next to Alpaca. Paste both and click **Connect**.

Live prices come from one exchange (IEX), so they can be a few cents off the full market. Charts use full-market prices for everything older than about 15 minutes.

### Other options

- **Webull**: full-market prices and volume. Needs a Webull brokerage account, API approval (1 to 2 business days or more) and a market data subscription for OpenAPI. You enter the key once.
- **Charles Schwab**: needs a Schwab brokerage account and an approved developer app (can take a few days). Schwab makes you sign in again every 7 days.

Your keys are saved only on your computer. On Windows they are encrypted. On a Mac they are in a file that only your user account can open. The dashboard reads prices only and has no code for orders or account details. Never share your keys or paste them into a chat.

From source, run `alpaca-proxy/start-alpaca.bat`, `webull-proxy/start-webull.bat` or `schwab-proxy/start-schwab.bat` the first time.

## Privacy

The dashboard runs on your computer. It downloads prices from Yahoo Finance, the live strip at the top from CNBC, the morning brief from the public `dinglebarrybonds/morning-brief` repository, and updates from this repository. If you connect Alpaca, Webull or Schwab, it also talks directly to that company. It doesn't send your data anywhere else.
