WEBULL PROXY - real-time data for the dashboard
===============================================

Gets prices from your Webull OpenAPI account and hands them to the dashboard,
the same way the Yahoo proxy does. Runs on http://localhost:3001

FIRST-TIME SETUP
  1. Double-click start-webull.bat. Notepad opens config.json.
  2. Replace PUT_YOUR_APP_KEY_HERE and PUT_YOUR_APP_SECRET_HERE with your
     Webull App Key and App Secret (from developer.webull.com). Keep the quotes.
  3. Save, close Notepad, and double-click start-webull.bat again.
  4. If your Webull account uses 2-step verification, the Webull app on your
     phone asks you to approve the connection. Approve it.

  NEVER paste your keys into a chat (including with Claude) and never share
  config.json. It stays on this computer only.

  "environment": "production" uses the real API. Use "sandbox" for a test key.

EVERY DAY
  Start Dashboard.bat starts this automatically if config.json exists.
  Leave the "Webull proxy" window open. In the dashboard pick
  "Source: Webull (real-time)".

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
