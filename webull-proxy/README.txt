WEBULL PROXY - real-time data for the dashboard
===============================================

Gets prices from your Webull OpenAPI account and hands them to the dashboard,
the same way the Yahoo proxy does. Runs on http://localhost:3001

TO CONNECT
  In the dashboard pick "Webull (live)" in the source list, or open
  http://localhost:3001/connect, and follow the steps on the page.
  If your Webull account uses 2-step verification, approve the request in the
  Webull app on your phone within 5 minutes.

  NEVER paste your keys into a chat and never share them. They are saved on
  this computer only, in the ".nq-dashboard" folder of your user folder (or the
  app's own data folder), encrypted on Windows. An older config.json in this
  folder still works.

EVERY DAY
  The desktop app starts this for you. From source, Start Dashboard.bat does.

WHAT COMES FROM WHERE
  - Stocks: Webull (needs the Nasdaq Basic OpenAPI subscription for real-time).
  - Futures NQ ES RTY YM CL GC ZN: Webull, front-month contract picked
    automatically. Needs the CME OpenAPI futures subscription; Webull says
    that subscription is "under active development". Until it works, these
    come from Yahoo automatically.
  - Dollar index (DX) and VIX: always Yahoo (not CME products).
  - News and Stocktwits sentiment: same as the Yahoo proxy.
  The window shows which source each request used ("webull", "yahoo" or
  "yahoo-fallback"), and http://localhost:3001/api/health lists any symbol
  that is falling back and why.

LIMITS
  Webull allows about 300 requests per minute per endpoint; the proxy stays
  under 240. Webull says only one device can use Level 1/Level 2 data at a time.
