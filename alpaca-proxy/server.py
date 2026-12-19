"""
Alpaca proxy for the NDX Breadth Dashboard.  Runs on http://localhost:3004

Same endpoints and response shapes as the other proxies:
  GET /api/health
  GET /api/history/{SYM}?bars=300
  GET /api/intraday/{SYM}?bars=400&tf=2
  GET /api/hourly/{SYM}?bars=250&tf=1h
  GET /api/quotes?symbols=AAPL,MSFT
Setup page: http://localhost:3004/connect

Works with Alpaca's free Basic plan and a free paper (practice) account:
  - Live prices come from the IEX exchange only, so they can be a few cents off the full market.
  - Candles older than about 15 minutes come from the full US market ("SIP"), which the free plan
    allows. Only the newest minutes are IEX, and they are replaced as full-market data arrives.
  - Daily closes, VIX, futures and the dollar index come from Yahoo.

Only Alpaca's market data address is used: this program contains no account or order code.
"""
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "yahoo-proxy"))
import server as yahoo  # noqa: E402
import connect_common as cc  # noqa: E402

PORT = int(os.environ.get("ALPACA_PROXY_PORT", "3004"))   # override only for testing
BASE = "https://data.alpaca.markets"
if os.environ.get("ALPACA_TEST_BASE", "").startswith("http://127.0.0.1:"):   # local fake server only
    BASE = os.environ["ALPACA_TEST_BASE"]
RATE_PER_MIN = 180      # the free plan allows 200
SIP_DELAY = 16 * 60     # free full-market data must be at least 15 minutes old
TTL_FULL, TTL_TAIL = 60, 15
DAY = 86400


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


class NotReady(RuntimeError):
    pass


class BadKey(RuntimeError):
    pass


# ---------------- saved keys ----------------
_lock = threading.RLock()
CFG = cc.load_secret("alpaca")   # key, secret
_auth_error = ""
FALLBACK = {}


def status():
    with _lock:
        has, err = bool(CFG.get("key") and CFG.get("secret")), _auth_error
    out = {"ok": False, "source": "alpaca", "fallback": dict(FALLBACK)}
    if not has:
        out.update(state="setup", message="Alpaca is not connected yet.")
    elif err:
        out.update(state="error", message=err)
    else:
        out.update(ok=True, state="ready", message="Connected. Live prices are on.")
    return out


def save_keys(d):
    global _auth_error
    key, sec = str(d.get("key", "")).strip(), str(d.get("secret", "")).strip()
    if len(key) < 8 or len(sec) < 8 or re.search(r"\s", key + sec):
        raise ValueError("Paste the full API Key and Secret Key.")
    try:
        request("stocks/snapshots", {"symbols": "AAPL", "feed": "iex"}, (key, sec))
    except BadKey:
        raise ValueError("Alpaca did not accept these keys. Copy both again, or generate a new pair in Alpaca.")
    with _lock:
        CFG.clear()
        CFG.update(key=key, secret=sec)
        _auth_error = ""
        cc.save_secret("alpaca", CFG)
    log("Alpaca connected.")


def forget():
    global _auth_error
    with _lock:
        CFG.clear()
        _auth_error = ""
        cc.save_secret("alpaca", {})


# ---------------- requests ----------------
_rl_lock, _rl = threading.Lock(), deque()


def rate_wait():
    while True:
        with _rl_lock:
            now = time.time()
            while _rl and now - _rl[0] > 60:
                _rl.popleft()
            if len(_rl) < RATE_PER_MIN:
                _rl.append(now)
                return
            wait = 60 - (now - _rl[0]) + 0.05
        time.sleep(min(wait, 2))


_sem = threading.Semaphore(4)


def request(path, params, pair):
    url = f"{BASE}/v2/{path}?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        rate_wait()
        try:
            with _sem, urllib.request.urlopen(urllib.request.Request(url, headers={
                    "APCA-API-KEY-ID": pair[0], "APCA-API-SECRET-KEY": pair[1], "Accept": "application/json"}), timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise BadKey("Alpaca: HTTP 401")
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            try:
                why = str(json.loads(e.read().decode("utf-8")).get("message", ""))[:100]
            except Exception:
                why = ""
            raise RuntimeError(f"Alpaca: HTTP {e.code} {why}".strip())
    raise RuntimeError("Alpaca: no answer")


def alpaca(path, params):
    global _auth_error
    st = status()
    if not st["ok"]:
        raise NotReady(st["message"])
    with _lock:
        pair = (CFG["key"], CFG["secret"])
    try:
        return request(path, params, pair)
    except BadKey:
        with _lock:
            if (CFG.get("key"), CFG.get("secret")) == pair:
                _auth_error = "Alpaca no longer accepts the saved keys. Enter a new pair."
        raise NotReady(_auth_error)


def iso(sec):
    return datetime.fromtimestamp(sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ms(s):
    """Alpaca time (RFC 3339, up to nanoseconds) -> milliseconds."""
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)$", s)
    if not m:
        raise ValueError("bad time " + s)
    d = datetime.fromisoformat(m.group(1) + m.group(3).replace("Z", "+00:00"))
    return int(d.timestamp() * 1000 + float(m.group(2) or 0) * 1000)


def bars(symbols, timeframe, start, end, feed):
    """{SYM: rows} for one or more symbols, following every page."""
    out = {s: [] for s in symbols}
    p = {"symbols": ",".join(symbols), "timeframe": timeframe, "start": iso(start), "end": iso(end),
         "feed": feed, "adjustment": "split", "limit": 10000, "sort": "asc"}
    for _ in range(20):
        j = alpaca("stocks/bars", p)
        for s, rows in (j.get("bars") or {}).items():
            out.setdefault(s, []).extend({"t": ms(b["t"]), "o": float(b["o"]), "h": float(b["h"]), "l": float(b["l"]),
                                          "c": float(b["c"]), "v": float(b.get("v") or 0)} for b in rows)
        if not j.get("next_page_token"):
            break
        p["page_token"] = j["next_page_token"]
    return out


# ---------------- fetchers ----------------
_cache, _cache_lock = {}, threading.Lock()


def cached(key, ttl, fn):
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (time.time(), val)
    return val


_full = {}              # sym -> full-market one-minute rows; later requests only ask for the newest part
_watch = set()          # symbols on the charts: their live minutes are fetched together in one request
_tail_lock = threading.Lock()


def full_minutes(sym):
    def load():
        old = _full.get(sym) or []
        now = time.time()
        start = old[-1]["t"] / 1000 - 300 if old else now - 7 * DAY
        rows = bars([sym], "1Min", start, now - SIP_DELAY, "sip")[sym]
        first, cut = (rows[0]["t"] if rows else float("inf")), (now - 8 * DAY) * 1000
        _full[sym] = [r for r in old if cut < r["t"] < first] + rows
        return _full[sym]
    return cached("full:" + sym, TTL_FULL, load)


def live_tail(sym):
    """The last ~20 minutes from IEX for every symbol on the charts."""
    with _tail_lock:
        new = sym not in _watch
        _watch.add(sym)
        if new:
            with _cache_lock:
                _cache.pop("tail", None)
        now = time.time()
        return cached("tail", TTL_TAIL, lambda: bars(sorted(_watch), "1Min", now - SIP_DELAY - 300, now, "iex")).get(sym) or []


def minute_rows(sym):
    full, tail = full_minutes(sym), live_tail(sym)
    last = full[-1]["t"] if full else 0
    rows = full + [r for r in tail if r["t"] > last]
    if not rows:
        raise RuntimeError("Alpaca returned no candles")
    return rows


def minute_of_day(t):
    et = yahoo.to_et(t)
    return et.hour * 60 + et.minute


def regular(rows):
    return [r for r in rows if 570 <= minute_of_day(r["t"]) < 960]


def from_open(rows, minutes):
    """Group into candles that start at 9:30 ET, like the other sources."""
    out, cur = [], None
    for r in rows:
        k = (yahoo.to_et(r["t"]).date(), (minute_of_day(r["t"]) - 570) // minutes)
        if cur != k:
            out.append(dict(r))
            cur = k
        else:
            b = out[-1]
            b["h"], b["l"], b["c"], b["v"] = max(b["h"], r["h"]), min(b["l"], r["l"]), r["c"], b["v"] + r["v"]
    return out


def with_fallback(sym, kind, alpaca_fn, yahoo_fn):
    if sym.startswith(("/", "^", "$")):
        return {**yahoo_fn(), "source": "yahoo"}
    try:
        out = {**alpaca_fn(), "source": "alpaca"}
        FALLBACK.pop(sym, None)
        return out
    except NotReady:
        raise                     # the dashboard switches to Yahoo and says why
    except Exception as e:
        reason = str(e)[:160]
        if FALLBACK.get(sym) != reason:
            log(f"  {sym} {kind}: {reason} -> using Yahoo")
        FALLBACK[sym] = reason
        return {**yahoo_fn(), "source": "yahoo-fallback"}


def get_history(sym, n):
    return {**yahoo.get_history(sym, n), "source": "yahoo"}


def get_intraday(sym, n, tf):
    def live():
        rows = minute_rows(sym)
        c = yahoo.aggregate(rows, tf * 60)[-n:]
        return {"closes": [x["c"] for x in c], "lastT": c[-1]["t"], "levels": yahoo.compute_levels(rows), "tf": tf}
    return with_fallback(sym, "intraday", live, lambda: yahoo.get_intraday(sym, n, tf))


# tf -> (Alpaca timeframe, days back, candle minutes)
PLAN = {"5m": ("5Min", 30, 5), "15m": ("15Min", 30, 15), "30m": ("30Min", 45, 30),
        "1h": ("30Min", 180, 60), "4h": ("30Min", 270, 60), "1d": ("1Day", 730, 390)}


def get_hourly(sym, n, tf):
    tf = {"d": "1d"}.get(tf.lower(), tf.lower())

    def live():
        minutes = regular(minute_rows(sym))
        if tf == "1m":
            return {"candles": minutes[-n:]}
        if tf not in PLAN:
            raise RuntimeError("bad tf " + tf)
        frame, days, size = PLAN[tf]
        now = time.time()
        today = yahoo.to_et(int(now * 1000)).date()

        def load():   # finished days never change, so they are loaded once a day
            rows = bars([sym], frame, now - days * DAY, now - SIP_DELAY, "sip")[sym]
            rows = [r for r in rows if yahoo.to_et(r["t"]).date() < today]
            return rows if tf == "1d" else from_open(regular(rows), size)
        rows = cached(f"c:{sym}:{tf}:{today}", DAY, load) + from_open(
            [r for r in minutes if yahoo.to_et(r["t"]).date() == today], size)
        if not rows:
            raise RuntimeError("Alpaca returned no candles")
        return {"candles": (yahoo.aggregate(rows, 14400) if tf == "4h" else rows)[-n:]}
    return with_fallback(sym, "candles", live, lambda: yahoo.get_hourly(sym, n, tf))


_delayed_ok = True      # some plans may refuse the delayed full-market snapshot; then only IEX is used


def get_quotes(symbols):
    """Latest trade for many stocks. A thinly traded stock can go a while without an IEX trade,
    so the 15-minute-delayed full-market trade is used when it is newer."""
    global _delayed_ok
    syms = sorted({s for s in symbols if s and s[0] not in "/$^"})
    out = {}

    def add(feed, ttl):
        for i in range(0, len(syms), 100):
            part = ",".join(syms[i:i + 100])
            for s, it in cached(f"q:{feed}:{part}", ttl, lambda: alpaca("stocks/snapshots", {"symbols": part, "feed": feed})).items():
                tr = (it or {}).get("latestTrade") or {}
                if tr.get("p") and tr.get("t"):
                    t = ms(tr["t"])
                    if s not in out or t > out[s]["t"]:
                        out[s] = {"price": float(tr["p"]), "t": t, "prevClose": None, "mcap": None}
    add("iex", 10)
    if _delayed_ok:
        try:
            add("delayed_sip", 60)
        except NotReady:
            raise
        except Exception as e:
            if any(c in str(e) for c in ("HTTP 400", "HTTP 403", "HTTP 422")):
                _delayed_ok = False
                log(f"  delayed full-market quotes not available ({e}); using IEX only")
    return {"quotes": out, "asof": int(time.time() * 1000), "source": "alpaca"}


# ---------------- connect page ----------------
BODY = """
<div class="card" id="steps"><h2>1. Get your free Alpaca key (a few minutes, one time)</h2><ol>
<li>Sign up at <a href="https://app.alpaca.markets/signup" target="_blank" rel="noopener">app.alpaca.markets</a>. You only need the free <b>paper trading</b> (practice) account. You don't have to add money.</li>
<li>Log in and make sure the account shown is <b>Paper</b>. A paper key can't touch real money, so it is the safest kind to use here.</li>
<li>On the <b>Home</b> page, find <b>API Keys</b> on the right side and generate a key.</li>
<li>Copy both the <b>Key</b> and the <b>Secret</b> right away. Alpaca shows the secret only once.</li></ol></div>
<div class="card" id="keys"><h2>2. Enter your key</h2>
<label for="k">API Key</label><input id="k" type="password" autocomplete="off" spellcheck="false">
<label for="s">Secret Key</label><input id="s" type="password" autocomplete="off" spellcheck="false">
<button id="save">Connect</button></div>
<div class="card dim">What you get for free: live prices from one exchange (IEX), which can be a few cents off the full market. Charts use full-market prices for everything older than about 15 minutes. There is no approval wait and no weekly sign-in.</div>
"""
SCRIPT = """
function show(j){$('#steps').hidden=j.state!=='setup';$('#keys').hidden=j.state==='ready'}
$('#save').onclick=e=>act(e.target,async()=>{await post('/connect/save',{key:$('#k').value,secret:$('#s').value});$('#k').value=$('#s').value=''});
"""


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

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        q = lambda k, d: (qs.get(k) or [d])[0]
        if u.path == "/connect":
            if not cc.host_ok(self, PORT):
                return cc.send(self, 403, {"error": "wrong address"})
            return cc.send(self, 200, cc.page("Connect Alpaca", BODY, SCRIPT), "text/html")
        parts = [p for p in u.path.split("/") if p]
        try:
            if parts[:1] != ["api"] or len(parts) < 2:
                return self.send_json(404, {"error": "not found"})
            ep, sym = parts[1], urllib.parse.unquote("/".join(parts[2:])).strip().upper()
            st = status()
            if ep == "health":
                return self.send_json(200, st)
            if not st["ok"]:
                raise NotReady(st["message"])
            if ep == "history":
                out = get_history(sym, int(q("bars", "300")))
            elif ep == "intraday":
                out = get_intraday(sym, int(q("bars", "400")), int(q("tf", "2")))
            elif ep == "hourly":
                out = get_hourly(sym, int(q("bars", "250")), q("tf", "1h"))
            elif ep == "quotes":
                out = get_quotes([s.strip().upper() for s in q("symbols", "").split(",")])
            else:
                return self.send_json(404, {"error": "unknown endpoint"})
            self.send_json(200, out)
        except NotReady as e:
            self.send_json(503, {"error": str(e)})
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
            elif self.path == "/connect/forget":
                forget()
            else:
                return cc.send(self, 404, {"error": "not found"})
            cc.send(self, 200, {"ok": True})
        except ValueError as e:
            cc.send(self, 400, {"error": str(e)})
        except Exception as e:
            log(f"connect failed: {type(e).__name__}")
            cc.send(self, 502, {"error": "Could not finish. Check your internet connection and try again."})


def main():
    # Windows lets two programs share a port silently: refuse to start a second copy instead
    ThreadingHTTPServer.allow_reuse_address = (sys.platform != "win32")
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        log(f"Alpaca proxy is ALREADY RUNNING on port {PORT}.")
        sys.exit(1)
    log(f"Alpaca proxy running on http://localhost:{PORT}  (setup page: http://localhost:{PORT}/connect)")
    if "--open" in sys.argv and not status()["ok"]:
        import webbrowser
        webbrowser.open(f"http://localhost:{PORT}/connect")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("stopped")


if __name__ == "__main__":
    main()
