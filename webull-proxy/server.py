"""
Webull proxy for the NDX Breadth Dashboard.  Runs on http://localhost:3001

Gives the dashboard the SAME endpoints and response shapes as yahoo-proxy:
  GET /api/health
  GET /api/history/{SYM}?bars=300
  GET /api/intraday/{SYM}?bars=400&tf=2
  GET /api/hourly/{SYM}?bars=250&tf=1h
  GET /api/news, /api/sentiment          (passed through to the Yahoo code)

Data comes from the official Webull OpenAPI (webull-openapi-python-sdk).
Any symbol Webull can't serve (no subscription, DX, VIX, errors) automatically
falls back to Yahoo, and every answer says which source it came from.

Setup page: http://localhost:3001/connect  (type your App Key / App Secret there)

Your keys stay on this computer, encrypted for your Windows user (see yahoo-proxy/connect_common.py).
An older config.json in this folder still works.
"""
import json
import logging
import os
import sys
import threading
import time
import urllib.parse
from collections import deque
from datetime import datetime, timezone, date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "yahoo-proxy"))
import server as yahoo  # noqa: E402  (reuse Yahoo fetchers, ET helpers, levels, news, sentiment)
import connect_common as cc  # noqa: E402

PORT = int(os.environ.get("WEBULL_PROXY_PORT", "3001"))   # override only for testing
CONFIG_PATH = os.path.join(HERE, "config.json")

FUTURES = {"/NQ": "NQ", "/ES": "ES", "/RTY": "RTY", "/YM": "YM",
           "/CL": "CL", "/GC": "GC", "/ZN": "ZN"}
YAHOO_ONLY = {"/DX", "$VIX"}          # not CME products: always from Yahoo
TF_MAP = {"1m": "M1", "5m": "M5", "15m": "M15", "30m": "M30", "1h": "M60", "4h": "M240", "1d": "D", "d": "D"}
TTL_DAILY, TTL_INTRA, TTL_CANDLE = 300, 15, 30


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------------- config + client ----------------
def load_config():
    """Keys typed on the Connect page, or the older config.json; {} when not set up."""
    cfg = cc.load_secret("webull")
    if cfg.get("app_key") or cfg.get("disconnected"):
        return cfg
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return {}
    ok = all(old.get(k) and "PUT_YOUR" not in old[k] for k in ("app_key", "app_secret"))
    return old if ok else {}


ENV = "production"
DC = None                       # the Webull client, once connected
CONN = {"state": "setup", "message": "Webull is not connected yet."}
_gen = 0                        # goes up with every connect / disconnect, so an old attempt can't win
_conn_lock = threading.Lock()
TOKEN_DIR = os.path.join(cc.DATA_DIR, "webull-token")


def connect(cfg):
    """Connect in the background; CONN tells the page and the dashboard how it is going."""
    global _gen, DC
    with _conn_lock:
        _gen += 1
        gen, DC = _gen, None
        if not cfg.get("app_key"):
            CONN.update(state="setup", message="Webull is not connected yet.")
            return
        CONN.update(state="connecting", message="Connecting. If the Webull app on your phone asks, approve it within 5 minutes: "
                                                "Menu, Messages, OpenAPI Notifications, Check Now.")
    threading.Thread(target=_connect, args=(dict(cfg), gen), daemon=True).start()


def _connect(cfg, gen):
    global DC, ENV
    env = str(cfg.get("environment", "production")).lower()
    client, state, msg = None, "error", ""
    try:
        from webull.core.client import ApiClient
        from webull.data.data_client import DataClient
        api = ApiClient(cfg["app_key"], cfg["app_secret"], "us")
        api.add_endpoint("us", "api.sandbox.webull.com" if env == "sandbox" else "api.webull.com")
        api.set_token_dir(TOKEN_DIR)
        # Silence the SDK's own logging: on errors it dumps whole requests (including your
        # App Key header) to the screen and to a log file. This proxy prints its own short lines.
        api._stream_logger_set = True
        api._file_logger_set = True
        wl = logging.getLogger("webull")
        wl.handlers[:] = [logging.NullHandler()]
        wl.propagate = False
        wl.setLevel(logging.CRITICAL)
        client = DataClient(api)
        state, msg = "ready", "Connected" + (" to the Webull sandbox (test data)." if env == "sandbox" else ".")
    except ImportError:
        msg = "The Webull add-on is missing. Run webull-proxy/start-webull.bat once; it installs it."
    except Exception as e:
        why = str(e)
        for k in (cfg["app_key"], cfg["app_secret"]):
            why = why.replace(k, "***")
        msg = "Webull did not connect. Check the keys, and approve the request in the Webull app if it asks. Webull said: " + why[:200]
    with _conn_lock:
        if gen != _gen:
            return
        DC, ENV = client, env
        CONN.update(state=state, message=msg)
    log("Webull: " + msg)


def save_keys(d):
    key, sec = str(d.get("app_key", "")).strip(), str(d.get("app_secret", "")).strip()
    if len(key) < 8 or len(sec) < 8 or " " in key + sec:
        raise ValueError("Paste the full App Key and App Secret.")
    cfg = {"app_key": key, "app_secret": sec, "environment": "sandbox" if d.get("environment") == "sandbox" else "production"}
    cc.save_secret("webull", cfg)
    drop_token()
    connect(cfg)


def drop_token():
    try:
        os.remove(os.path.join(TOKEN_DIR, "token.txt"))
    except OSError:
        pass


def forget():
    cc.save_secret("webull", {"disconnected": True})   # also stops an older config.json from being used
    drop_token()
    connect({})


BODY = """
<div class="card" id="steps"><h2>1. Get your Webull key (one time)</h2><ol>
<li>You need an open Webull brokerage account. Log in at <a href="https://www.webull.com/" target="_blank" rel="noopener">webull.com</a>, click your picture at the top right, then <b>Developer Console</b>.</li>
<li>Go to <b>Access Credentials</b>, then <b>API Keys</b>, and click <b>Apply for API Service</b>. Webull says approval takes 1 to 2 business days at the earliest.</li>
<li>When approved, click <b>Register an API Application</b>, fill in the form, then click <b>Generate Key</b>. The App Key and App Secret are shown only once, so copy them right away.</li>
<li>Live prices also need a market data subscription for OpenAPI: log in at <a href="https://www.webullapp.com/quote" target="_blank" rel="noopener">webullapp.com/quote</a>, click your picture, then <b>Advanced Quotes</b>. Check the price there. A quotes subscription bought in the phone app does not count for this.</li></ol></div>
<div class="card" id="keys"><h2>2. Enter your key</h2>
<label for="k">App Key</label><input id="k" type="password" autocomplete="off" spellcheck="false">
<label for="s">App Secret</label><input id="s" type="password" autocomplete="off" spellcheck="false">
<label for="env">Key type</label><select id="env"><option value="production">Normal (live data)</option><option value="sandbox">Sandbox / paper trading (test data)</option></select>
<button id="save">Connect</button></div>
<div class="card" id="again" hidden><button id="retry" style="margin-top:0">Try again with the saved key</button></div>
"""
SCRIPT = """
function show(j){const s=j.state;$('#steps').hidden=s!=='setup';$('#keys').hidden=s==='ready'||s==='connecting';$('#again').hidden=s!=='error'}
$('#save').onclick=e=>act(e.target,async()=>{await post('/connect/save',{app_key:$('#k').value,app_secret:$('#s').value,environment:$('#env').value});$('#k').value=$('#s').value=''});
$('#retry').onclick=e=>act(e.target,()=>post('/connect/retry'));
"""


# ---------------- rate limit (Webull: 300 requests / 60 s per endpoint) ----------------
_rl_lock = threading.Lock()
_rl = {}


def rate_wait(endpoint, limit=240, window=60.0):
    while True:
        with _rl_lock:
            q = _rl.setdefault(endpoint, deque())
            now = time.time()
            while q and now - q[0] > window:
                q.popleft()
            if len(q) < limit:
                q.append(now)
                return
            wait = window - (now - q[0]) + 0.05
        time.sleep(min(wait, 2))


_sem = threading.Semaphore(6)


def call(endpoint, fn, *a, **kw):
    """Call an SDK method, return parsed JSON or raise with a readable message."""
    rate_wait(endpoint)
    with _sem:
        last = None
        for attempt in range(2):
            try:
                resp = fn(*a, **kw)
                code = getattr(resp, "status_code", 200)
                body = resp.json() if hasattr(resp, "json") else resp
                if code != 200:
                    raise RuntimeError(f"HTTP {code}: {str(body)[:200]}")
                return body
            except Exception as e:  # SDK raises ServerException / ClientException
                last = e
                msg = str(e)
                if any(s in msg for s in ("403", "401", "417", "NOT_SUBSCRIBED", "ILLEGAL", "INVALID")):
                    break
                if "429" in msg:
                    time.sleep(2)
                else:
                    time.sleep(0.6)
        raise RuntimeError(str(last)[:300])


# ---------------- parsing ----------------
def _find_bars(x):
    if isinstance(x, list):
        if x and isinstance(x[0], dict) and ("close" in x[0] or "c" in x[0]):
            return x
        for e in x:
            r = _find_bars(e)
            if r:
                return r
    elif isinstance(x, dict):
        for k in ("result", "results", "bars", "data", "list", "items"):
            if k in x:
                r = _find_bars(x[k])
                if r:
                    return r
        for v in x.values():
            if isinstance(v, (list, dict)):
                r = _find_bars(v)
                if r:
                    return r
    return None


def _ms(v):
    if v is None:
        return None
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().lstrip("-").isdigit()):
        n = float(v)
        return int(n if n > 1e12 else n * 1000)
    s = str(v).strip().replace("Z", "+00:00")
    if len(s) >= 5 and (s[-5] in "+-") and s[-3] != ":":  # +0000 -> +00:00
        s = s[:-2] + ":" + s[-2:]
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)  # Webull bar times are UTC
    return int(d.timestamp() * 1000)


def _f(v, d=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def parse_bars(payload):
    raw = _find_bars(payload) or []
    rows = []
    for b in raw:
        t = _ms(b.get("time") or b.get("t") or b.get("timestamp") or b.get("trade_time"))
        c = _f(b.get("close", b.get("c")))
        if t is None or c is None:
            continue
        o = _f(b.get("open", b.get("o")), c)
        rows.append({"t": t, "o": o, "h": _f(b.get("high", b.get("h")), max(o, c)),
                     "l": _f(b.get("low", b.get("l")), min(o, c)), "c": c,
                     "v": _f(b.get("volume", b.get("v")), 0) or 0})
    rows.sort(key=lambda r: r["t"])
    return rows


# ---------------- futures contract resolution ----------------
MONTH_CODES = "FGHJKMNQUVXZ"
_contract = {}       # code -> (symbol, resolved_on_date)
_contract_lock = threading.Lock()


def _third_friday(y, m):
    d = date(y, m, 15)
    return d + timedelta(days=(4 - d.weekday()) % 7)


def guess_front(code, today=None):
    """Fallback if Webull's main-contract lookup fails."""
    today = today or date.today()
    y, m = today.year, today.month
    if code in ("NQ", "ES", "RTY", "YM", "ZN"):
        months = [3, 6, 9, 12]
        for k in range(0, 15):
            mm = (m - 1 + k) % 12 + 1
            yy = y + (m - 1 + k) // 12
            if mm in months:
                roll = _third_friday(yy, mm) - timedelta(days=8 if code != "ZN" else 40)
                if today < roll:
                    return f"{code}{MONTH_CODES[mm - 1]}{yy % 10}"
    if code == "CL":
        mm, yy = m + 2, y
        while mm > 12:
            mm, yy = mm - 12, yy + 1
        return f"CL{MONTH_CODES[mm - 1]}{yy % 10}"
    if code == "GC":
        for k in range(1, 14):
            mm = (m - 1 + k) % 12 + 1
            yy = y + (m - 1 + k) // 12
            if mm in (2, 4, 6, 8, 10, 12):
                return f"GC{MONTH_CODES[mm - 1]}{yy % 10}"
    return code


def resolve_contract(code):
    today = date.today()
    with _contract_lock:
        hit = _contract.get(code)
        if hit and hit[1] == today:
            return hit[0]
    sym = None
    try:
        body = call("futures_instruments", DC.instrument.get_futures_instrument,
                    symbols=f"{code}main", category="US_FUTURES")
        items = body if isinstance(body, list) else (body.get("result") or body.get("data") or body.get("list") or [body])
        for it in items if isinstance(items, list) else [items]:
            if isinstance(it, dict):
                s = it.get("contract_symbol") or it.get("real_symbol") or it.get("symbol")
                if s:
                    sym = s
                    break
    except Exception as e:
        log(f"  main-contract lookup for {code} failed ({e}); using calendar guess")
    sym = sym or guess_front(code)
    with _contract_lock:
        _contract[code] = (sym, today)
    log(f"  {code} front contract -> {sym}")
    return sym


# ---------------- Webull fetchers ----------------
_cache = {}
_cache_lock = threading.Lock()


def cached(key, ttl, fn):
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (time.time(), val)
    return val


def wb_bars(sym, timespan, count, ext=True):
    """Bars from Webull for a dashboard symbol (/NQ style or stock)."""
    count = int(count)
    if sym in FUTURES:
        contract = resolve_contract(FUTURES[sym])
        body = call("futures_bars", DC.futures_market_data.get_futures_history_bars,
                    contract, "US_FUTURES", timespan,   # futures endpoint takes a comma-separated string
                    count=str(min(count, 1200)),        # futures max is 1200 even for M1
                    real_time_required=True)
    else:
        body = call("stock_bars", DC.market_data.get_batch_history_bar,
                    [sym], "US_STOCK", timespan, count=str(min(count, 1650 if timespan == "M1" else 1200)),
                    real_time_required=True,
                    trading_sessions=(["PRE", "RTH", "ATH"] if ext and timespan != "D" else None))
    rows = parse_bars(body)
    if not rows:
        raise RuntimeError("Webull returned no bars")
    return rows


# which symbols are currently being served by Yahoo instead of Webull, and why
FALLBACK = {}


def with_fallback(sym, kind, webull_fn, yahoo_fn):
    if sym in YAHOO_ONLY:
        out = yahoo_fn()
        out["source"] = "yahoo"
        return out
    try:
        out = webull_fn()
        out["source"] = "webull"
        FALLBACK.pop(sym, None)
        return out
    except Exception as e:
        reason = str(e)[:160]
        if FALLBACK.get(sym) != reason:
            log(f"  {sym} {kind}: Webull failed ({reason}) -> using Yahoo")
        FALLBACK[sym] = reason
        out = yahoo_fn()
        out["source"] = "yahoo-fallback"
        return out


def wb_last_price(sym):
    """Latest regular-session price for a stock from Webull's snapshot: (price, ms) or None."""
    body = call("stock_snapshot", DC.market_data.get_snapshot, [sym], "US_STOCK")
    items = body if isinstance(body, list) else (body.get("result") or body.get("data") or [body])
    for it in items:
        if isinstance(it, dict) and _f(it.get("price")) is not None:
            return _f(it.get("price")), _ms(it.get("last_trade_time") or it.get("trade_time"))
    return None


def get_quotes(symbols):
    """Live prices for many stocks in one go (Webull snapshot, 100 per request), including
    pre-market and after-hours trades. Returns {quotes: {SYM: {price, t, status, close, prevClose, mcap}}}."""
    out = {}
    syms = [s for s in symbols if s and s not in FUTURES and not s.startswith("$")]
    for i in range(0, len(syms), 100):
        chunk = syms[i:i + 100]
        body = cached("q:" + ",".join(chunk), 10, lambda: call("stock_snapshot", DC.market_data.get_snapshot,
                                                                chunk, "US_STOCK", extend_hour_required=True))
        items = body if isinstance(body, list) else (body.get("result") or body.get("data") or [])
        for it in items:
            if not isinstance(it, dict) or not it.get("symbol"):
                continue
            reg_p, reg_t = _f(it.get("price")), _ms(it.get("last_trade_time"))
            ext_p, ext_t = _f(it.get("extend_hour_last_price")), _ms(it.get("extend_hour_last_trade_time"))
            # newest trade wins: pre-market / after-hours price when it is more recent than the regular one
            price, t = (ext_p, ext_t) if (ext_p is not None and ext_t and (not reg_t or ext_t > reg_t)) else (reg_p, reg_t)
            if price is None:
                continue
            out[it["symbol"].upper()] = {
                "price": price, "t": t, "status": it.get("trade_status"),
                "close": _f(it.get("close")), "prevClose": _f(it.get("pre_close")),
                "mcap": _f(it.get("market_value")),
            }
    return {"quotes": out, "asof": int(time.time() * 1000), "source": "webull"}


def get_history(sym, bars):
    def wb():
        rows = list(cached(f"d:{sym}", TTL_DAILY, lambda: wb_bars(sym, "D", max(bars, 300), ext=False)))
        closes = [r["c"] for r in rows]
        last_t = rows[-1]["t"]
        # Webull's daily bars stop at the last finished session; add today from the live snapshot
        if sym not in FUTURES:
            try:
                snap = cached(f"s:{sym}", 60, lambda: wb_last_price(sym))
                if snap and snap[1] and yahoo.to_et(snap[1]).date() > yahoo.to_et(last_t + 6 * 3600 * 1000).date():
                    closes.append(snap[0])
                    last_t = snap[1]
            except Exception as e:
                log(f"  {sym} snapshot failed ({str(e)[:80]}); daily bars end at last close")
        return {"closes": closes[-bars:], "lastT": last_t}
    return with_fallback(sym, "history", wb, lambda: yahoo.get_history(sym, bars))


def get_intraday(sym, bars, tf):
    def wb():
        rows = cached(f"m1:{sym}", TTL_INTRA, lambda: wb_bars(sym, "M1", 1650))
        cand = yahoo.aggregate(rows, tf * 60)[-bars:]
        return {"closes": [c["c"] for c in cand], "lastT": cand[-1]["t"],
                "levels": yahoo.compute_levels(rows), "tf": tf}
    return with_fallback(sym, "intraday", wb, lambda: yahoo.get_intraday(sym, bars, tf))


def get_hourly(sym, bars, tf):
    tf = tf.lower()
    ts = TF_MAP.get(tf)

    def wb():
        if not ts:
            raise RuntimeError(f"bad tf {tf}")
        rows = cached(f"c:{sym}:{ts}", TTL_CANDLE if ts != "D" else TTL_DAILY,
                      lambda: wb_bars(sym, ts, bars, ext=False))
        if ts == "D" and sym not in FUTURES and rows:
            # Webull's daily bars stop at the last finished session: build today's candle
            # from today's regular-session 5-minute bars
            try:
                today = yahoo.to_et(int(time.time() * 1000)).date()
                if yahoo.to_et(rows[-1]["t"] + 6 * 3600 * 1000).date() < today:
                    m5 = cached(f"c:{sym}:M5today", TTL_CANDLE, lambda: wb_bars(sym, "M5", 100, ext=False))
                    td = [r for r in m5 if yahoo.to_et(r["t"]).date() == today
                          and (yahoo.to_et(r["t"]).hour, yahoo.to_et(r["t"]).minute) >= (9, 30)]
                    if td:
                        rows = list(rows) + [{"t": td[0]["t"], "o": td[0]["o"], "h": max(r["h"] for r in td),
                                              "l": min(r["l"] for r in td), "c": td[-1]["c"],
                                              "v": sum(r.get("v") or 0 for r in td)}]
            except Exception as e:
                log(f"  {sym} today's daily candle failed ({str(e)[:80]})")
        return {"candles": rows[-bars:]}
    return with_fallback(sym, "candles", wb, lambda: yahoo.get_hourly(sym, bars, tf))


# ---------------- HTTP ----------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        q = lambda k, d: (qs.get(k) or [d])[0]
        parts = [p for p in u.path.split("/") if p]
        t0 = time.time()
        if u.path == "/connect":
            if not cc.host_ok(self, PORT):
                return cc.send(self, 403, {"error": "wrong address"})
            return cc.send(self, 200, cc.page("Connect Webull", BODY, SCRIPT), "text/html")
        try:
            if parts[:1] != ["api"] or len(parts) < 2:
                return self.send_json(404, {"error": "not found"})
            ep = parts[1]
            sym = urllib.parse.unquote("/".join(parts[2:])).strip().upper() if len(parts) > 2 else ""
            if ep == "health":
                out = {"ok": CONN["state"] == "ready", "source": "webull", "environment": ENV, **CONN,
                       "contracts": {k: v[0] for k, v in _contract.items()},
                       "fallback": dict(FALLBACK)}
            elif DC is None and ep in ("history", "intraday", "hourly", "quotes"):
                return self.send_json(503, {"error": CONN["message"]})
            elif ep == "history":
                out = get_history(sym, int(q("bars", "300")))
            elif ep == "intraday":
                out = get_intraday(sym, int(q("bars", "400")), int(q("tf", "2")))
            elif ep == "hourly":
                out = get_hourly(sym, int(q("bars", "250")), q("tf", "1h"))
            elif ep == "quotes":
                out = get_quotes([s.strip().upper() for s in q("symbols", "").split(",")])
            elif ep == "news":
                out = yahoo.get_news(int(q("limit", "60")))
            elif ep == "sentiment":
                out = yahoo.get_sentiment()
            else:
                return self.send_json(404, {"error": "unknown endpoint"})
            if ep not in ("health", "quotes"):   # quotes runs every 30 s: keep the log quiet
                src = out.get("source", "") if isinstance(out, dict) else ""
                log(f"{ep:9} {sym:8} {src:15} {int((time.time() - t0) * 1000)}ms")
            self.send_json(200, out)
        except Exception as e:
            log(f"FAILED {u.path}: {e}")
            self.send_json(502, {"error": str(e)})

    def do_POST(self):
        if not cc.post_ok(self, PORT):
            return cc.send(self, 403, {"error": "refused"})
        try:
            d = cc.read_json(self)
            if self.path == "/connect/save":
                save_keys(d)
            elif self.path == "/connect/retry":
                connect(load_config())
            elif self.path == "/connect/forget":
                forget()
            else:
                return cc.send(self, 404, {"error": "not found"})
            cc.send(self, 200, {"ok": True})
        except ValueError as e:
            cc.send(self, 400, {"error": str(e)})
        except Exception as e:
            log(f"connect failed: {type(e).__name__}")
            cc.send(self, 500, {"error": "Could not save the keys on this computer."})


def main():
    # Windows lets two programs share a port silently, so an old copy would keep answering.
    # Refuse to start a second copy instead.
    ThreadingHTTPServer.allow_reuse_address = (sys.platform != "win32")
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        log(f"Webull proxy is ALREADY RUNNING on port {PORT} (another window). Close the other window first, then run this again.")
        sys.exit(1)
    log(f"Webull proxy running on http://localhost:{PORT}  (setup page: http://localhost:{PORT}/connect)")
    cfg = load_config()
    connect(cfg)
    if "--open" in sys.argv and not cfg.get("app_key"):
        import webbrowser
        webbrowser.open(f"http://localhost:{PORT}/connect")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("stopped")


if __name__ == "__main__":
    main()
