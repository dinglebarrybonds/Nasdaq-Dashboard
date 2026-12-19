SCHWAB PROXY - live prices from your own Charles Schwab account
===============================================================

Runs on http://localhost:3003. The desktop app starts it for you.

TO CONNECT
  In the dashboard pick "Schwab (live)" in the source list, or open
  http://localhost:3003/connect, and follow the steps on the page.

GOOD TO KNOW
  - Schwab has to approve your developer app first. That can take a few days.
  - Schwab ends every sign-in after 7 days, so you sign in again once a week.
  - Live prices and intraday charts come from Schwab. Daily closes, futures and
    the dollar index come from Yahoo.
  - It only reads prices. It has no account or order code.
  - Your key is saved on this computer only, in the ".nq-dashboard" folder of
    your user folder (or the app's own data folder), encrypted on Windows.
