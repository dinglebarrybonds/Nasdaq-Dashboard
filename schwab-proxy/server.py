"""
Charles Schwab proxy for the NDX Breadth Dashboard.  Runs on http://localhost:3003

Same endpoints and response shapes as yahoo-proxy and webull-proxy:
  GET /api/health
  GET /api/history/{SYM}?bars=300
  GET /api/intraday/{SYM}?bars=400&tf=2
  GET /api/hourly/{SYM}?bars=250&tf=1h
  GET /api/quotes?symbols=AAPL,MSFT
Setup page: http://localhost:3003/connect

Live prices and intraday candles come from Schwab's Market Data API with your own app key.
Daily closes come from Yahoo (closing prices are not affected by the delay), which saves Schwab's
limit of about 120 requests a minute for live data. Futures and the dollar index also use Yahoo.

Only Schwab's market data endpoints are used: this program contains no account or order code.
"""
import base64
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "yahoo-proxy"))
import server as yahoo  # noqa: E402
import connect_common as cc  # noqa: E402

PORT = int(os.environ.get("SCHWAB_PROXY_PORT", "3003"))   # override only for testing
BASE = "https://api.schwabapi.com"
if os.environ.get("SCHWAB_TEST_BASE", "").startswith("http://127.0.0.1:"):   # local fake server only
    BASE = os.environ["SCHWAB_TEST_BASE"]
DEFAULT_CALLBACK = "https://127.0.0.1:8182"
LOGIN_DAYS = 7          # Schwab ends every sign-in after 7 days
RATE_PER_MIN = 110      # Schwab allows about 120
TTL_INTRA, TTL_CANDLE, TTL_DAILY = 20, 60, 300


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------------- saved keys + sign-in ----------------
_lock = threading.RLock()
CFG = cc.load_secret("schwab")   # app_key, app_secret, callback, refresh_token, login_at
_access = {"token": None, "until": 0}
_pending_state = None
_last_error = ""
FALLBACK, DELAYED = {}, {"on": False}


class NeedLogin(RuntimeError):
    pass


def status():
    with _lock:
        c, err = dict(CFG), _last_error
    out = {"ok": False, "source": "schwab"}
    if not c.get("app_key") or not c.get("app_secret"):
        out.update(state="setup", message="Schwab is not connected yet.")
        return out
    ends = c.get("login_at", 0) + LOGIN_DAYS * 86400
    if not c.get("refresh_token") or time.time() > ends:
        out.update(state="login", message=err or ("Your weekly Schwab sign-in has ended. Sign in again."
                                                  if c.get("login_at") else "Key saved. Now sign in to Schwab."))
        return out
    out.update(ok=True, state="ready", loginEnds=int(ends * 1000), fallback=dict(FALLBACK), delayed=DELAYED["on"],
               message="Connected. Your sign-in lasts until " + time.strftime("%a %b %d, %I:%M %p", time.localtime(ends)) + ".")
    return out


def token_request(form):
    with _lock:
        pair = f"{CFG['app_key']}:{CFG['app_secret']}"
    req = urllib.request.Request(BASE + "/v1/oauth/token", data=urllib.parse.urlencode(form).encode(), headers={
        "Authorization": "Basic " + base64.b64encode(pair.encode()).decode(),
        "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def use_tokens(tok, new_login):
    with _lock:
        _access.update(token=tok["access_token"], until=time.time() + int(tok.get("expires_in", 1800)) - 90)
        CFG["refresh_token"] = tok.get("refresh_token") or CFG.get("refresh_token")
        if new_login:
            CFG["login_at"] = time.time()
        cc.save_secret("schwab", CFG)


def access_token(rejected=None):
    """A valid access token. Pass the one Schwab just rejected to get a new one."""
    global _last_error
    with _lock:
        st = status()
        if not st["ok"]:
            raise NeedLogin(st["message"])
        if _access["token"] and _access["token"] != rejected and time.time() < _access["until"]:
            return _access["token"]
        try:
            use_tokens(token_request({"grant_type": "refresh_token", "refresh_token": CFG["refresh_token"]}), False)
        except urllib.error.HTTPError as e:
            if e.code in (400, 401):   # the sign-in is no longer valid; other errors are temporary
                CFG.pop("refresh_token", None)
                cc.save_secret("schwab", CFG)
                _last_error = "Schwab ended the sign-in. Sign in again."
                raise NeedLogin(_last_error)
            raise RuntimeError(f"Schwab sign-in service: HTTP {e.code}")
        return _access["token"]


def login_url():
    global _pending_state
    with _lock:
        _pending_state = secrets.token_urlsafe(16)
        return BASE + "/v1/oauth/authorize?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": CFG["app_key"], "redirect_uri": CFG["callback"], "state": _pending_state})


def finish_login(pasted):
    global _last_error, _pending_state
    q = urllib.parse.parse_qs(urllib.parse.urlparse(pasted.strip()).query)
    code = (q.get("code") or [""])[0]
    if not code:
        raise ValueError('That address has no sign-in code. Copy the whole address from the page that would not load; it contains "code=".')
    st = (q.get("state") or [""])[0]
    if st and st != _pending_state:
        raise ValueError("That address is from an older sign-in. Click Sign in to Schwab again and use the new address.")
    try:
        tok = token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": CFG["callback"]})
    except urllib.error.HTTPError as e:
        raise ValueError(f"Schwab did not accept it (HTTP {e.code}). The address works once and only for a short time, "
                         "so sign in again and paste it right away. If it keeps failing, check the App Key, Secret and callback URL.")
    use_tokens(tok, True)
    _pending_state, _last_error = None, ""
    log("Signed in to Schwab.")


def save_keys(d):
    global _last_error
    key, sec = str(d.get("app_key", "")).strip(), str(d.get("app_secret", "")).strip()
    cb = str(d.get("callback") or DEFAULT_CALLBACK).strip()
    if len(key) < 8 or len(sec) < 8 or " " in key + sec:
        raise ValueError("Paste the full App Key and Secret.")
    if not cb.startswith("https://"):
        raise ValueError("The callback URL must start with https://")
    with _lock:
        CFG.clear()
        CFG.update(app_key=key, app_secret=sec, callback=cb)
        _access.update(token=None, until=0)
        _last_error = ""
        cc.save_secret("schwab", CFG)


def forget():
    with _lock:
        CFG.clear()
        _access.update(token=None, until=0)
        cc.save_secret("schwab", {})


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


def market(path, params):
    url = f"{BASE}/marketdata/v1/{path}?" + urllib.parse.urlencode(params)
    rejected = None
    for attempt in range(3):
        tok = access_token(rejected)
        rate_wait()
        try:
            with _sem, urllib.request.urlopen(urllib.request.Request(
                    url, headers={"Authorization": "Bearer " + tok, "Accept": "application/json"}), timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401 and rejected is None:
                rejected = tok
                continue
            if e.code in (429, 500, 502, 503) and attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"Schwab: HTTP {e.code}")
    raise RuntimeError("Schwab: no answer")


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


def schwab_symbol(sym):
    return sym.replace(".", "/")   # BRK.B is BRK/B at Schwab


def candles(sym, freq, days, ext, start_ms=None, daily=False):
    now = int(time.time() * 1000)
    # dates are always sent: without an end date Schwab stops at the previous trading day
    p = {"symbol": schwab_symbol(sym), "startDate": start_ms or now - days * 86400000, "endDate": now + 86400000,
         "needExtendedHoursData": "true" if ext else "false"}
    p.update({"periodType": "year", "period": 1, "frequencyType": "daily", "frequency": 1} if daily else
             {"periodType": "day", "period": 1, "frequencyType": "minute", "frequency": freq})
    rows = []
    for b in market("pricehistory", p).get("candles") or []:
        if b.get("close") is not None and b.get("datetime"):
            c = float(b["close"])
            rows.append({"t": int(b["datetime"]), "o": float(b.get("open", c)), "h": float(b.get("high", c)),
                         "l": float(b.get("low", c)), "c": c, "v": float(b.get("volume") or 0)})
    rows.sort(key=lambda r: r["t"])
    return rows


_minute = {}   # sym -> one-minute rows so far; later requests only ask for the newest part


def minute_rows(sym):
    def load():
        old = _minute.get(sym)
        rows = candles(sym, 1, 7, True, start_ms=old[-1]["t"] - 5 * 60000 if old else None)
        if old:
            first = rows[0]["t"] if rows else float("inf")
            cut = int(time.time() * 1000) - 8 * 86400000
            rows = [r for r in old if cut < r["t"] < first] + rows
        if not rows:
            raise RuntimeError("Schwab returned no candles")
        _minute[sym] = rows
        return rows
    return cached("m1:" + sym, TTL_INTRA, load)


def hours_from_open(rows):
    """60-minute candles that start at 9:30 ET, like the other sources."""
    out, cur = [], None
    for r in rows:
        et = yahoo.to_et(r["t"])
        k = (et.date(), (et.hour * 60 + et.minute - 570) // 60)
        if cur != k:
            out.append(dict(r))
            cur = k
        else:
            b = out[-1]
            b["h"], b["l"], b["c"], b["v"] = max(b["h"], r["h"]), min(b["l"], r["l"]), r["c"], b["v"] + r["v"]
    return out


def with_fallback(sym, kind, schwab_fn, yahoo_fn):
    if sym.startswith(("/", "^")):
        return {**yahoo_fn(), "source": "yahoo"}
    try:
        out = {**schwab_fn(), "source": "schwab"}
        FALLBACK.pop(sym, None)
        return out
    except NeedLogin:
        raise                     # the dashboard switches to Yahoo and says why
    except Exception as e:
        reason = str(e)[:160]
        if FALLBACK.get(sym) != reason:
            log(f"  {sym} {kind}: {reason} -> using Yahoo")
        FALLBACK[sym] = reason
        return {**yahoo_fn(), "source": "yahoo-fallback"}


def get_history(sym, bars):
    return {**yahoo.get_history(sym, bars), "source": "yahoo"}


def get_intraday(sym, bars, tf):
    def live():
        rows = minute_rows(sym)
        c = yahoo.aggregate(rows, tf * 60)[-bars:]
        return {"closes": [x["c"] for x in c], "lastT": c[-1]["t"], "levels": yahoo.compute_levels(rows), "tf": tf}
    return with_fallback(sym, "intraday", live, lambda: yahoo.get_intraday(sym, bars, tf))


def _minute_of_day(ms):
    et = yahoo.to_et(ms)
    return et.hour * 60 + et.minute


def get_hourly(sym, bars, tf):
    tf = {"d": "1d"}.get(tf.lower(), tf.lower())

    def load():
        if tf == "1d":
            rows = candles(sym, 1, 730, False, daily=True)
            today = yahoo.to_et(int(time.time() * 1000)).date()
            if rows and yahoo.to_et(rows[-1]["t"] + 6 * 3600000).date() < today:   # add today's candle so far
                td = [r for r in minute_rows(sym) if yahoo.to_et(r["t"]).date() == today and 570 <= _minute_of_day(r["t"]) < 960]
                if td:
                    rows.append({"t": td[0]["t"], "o": td[0]["o"], "h": max(r["h"] for r in td), "l": min(r["l"] for r in td),
                                 "c": td[-1]["c"], "v": sum(r["v"] for r in td)})
            return rows
        plan = {"1m": (1, 5), "5m": (5, 30), "15m": (15, 30), "30m": (30, 45), "1h": (30, 180), "4h": (30, 270)}
        if tf not in plan:
            raise RuntimeError("bad tf " + tf)
        rows = candles(sym, *plan[tf], False)
        if tf in ("1h", "4h"):
            rows = hours_from_open(rows)
        return yahoo.aggregate(rows, 14400) if tf == "4h" else rows

    def live():
        rows = cached(f"c:{sym}:{tf}", TTL_DAILY if tf == "1d" else TTL_CANDLE, load)
        if not rows:
            raise RuntimeError("Schwab returned no candles")
        return {"candles": rows[-bars:]}
    return with_fallback(sym, "candles", live, lambda: yahoo.get_hourly(sym, bars, tf))


def get_quotes(symbols):
    """Latest trade, including pre-market and after-hours, for many stocks in one request."""
    back = {schwab_symbol(s): s for s in symbols if s and s[0] not in "/$^"}
    if not back:
        return {"quotes": {}, "asof": int(time.time() * 1000), "source": "schwab"}
    names = ",".join(back)
    body = cached("q:" + names, 10, lambda: market("quotes", {"symbols": names, "fields": "quote"}))
    out, delayed = {}, 0
    for k, it in body.items():
        q = it.get("quote") if isinstance(it, dict) else None
        if k not in back or not q or not q.get("lastPrice"):
            continue
        delayed += it.get("realtime") is False
        out[back[k]] = {"price": float(q["lastPrice"]), "t": q.get("tradeTime"), "prevClose": q.get("closePrice"), "mcap": None}
    DELAYED["on"] = delayed > len(out) / 2
    return {"quotes": out, "asof": int(time.time() * 1000), "source": "schwab"}


# ---------------- connect page ----------------
BODY = """
<div class="card" id="steps"><h2>1. Get your own Schwab key (one time)</h2><ol>
<li>You need a Charles Schwab brokerage account. Register at <a href="https://developer.schwab.com/" target="_blank" rel="noopener">developer.schwab.com</a>. This is a separate login from your brokerage account.</li>
<li>Open <b>Dashboard</b>, then <b>Apps</b>, and create an app. For the API product choose the <b>Market Data</b> one. The dashboard only reads prices, so it does not need trading access.</li>
<li>Type any name and description. For the callback URL paste exactly: <code>https://127.0.0.1:8182</code></li>
<li>Wait until the app's status is <b>Ready For Use</b>. "Approved - Pending" is not ready yet. Schwab can take a few days.</li>
<li>Open the app and copy its App Key and Secret into the boxes below.</li></ol></div>
<div class="card" id="keys"><h2>2. Enter your key</h2>
<label for="k">App Key</label><input id="k" type="password" autocomplete="off" spellcheck="false">
<label for="s">Secret</label><input id="s" type="password" autocomplete="off" spellcheck="false">
<details style="margin-top:10px"><summary class="dim">I used a different callback URL</summary><label for="cb">Callback URL (must match your Schwab app exactly)</label><input id="cb" value="https://127.0.0.1:8182" spellcheck="false"></details>
<button id="save">Save key</button></div>
<div class="card" id="login" hidden><h2>Sign in to Schwab (once a week)</h2><ol>
<li>Click the button. Sign in with your normal <b>Schwab brokerage</b> login and approve access. You type your password only on Schwab's own site.</li>
<li>At the end the browser says <b>the page can't be reached</b>. That is expected.</li>
<li>Right away, copy the whole address from the address bar, come back here and paste it.</li></ol>
<button id="go">Sign in to Schwab</button>
<label for="u">Address from the page that can't be reached</label><input id="u" type="password" autocomplete="off" spellcheck="false" placeholder="https://127.0.0.1:8182/?code=…">
<button id="fin">Finish</button><div class="dim" style="margin-top:10px">Schwab ends every sign-in after 7 days, so you repeat this step weekly. Your key stays saved.</div></div>
"""
SCRIPT = """
function show(j){const s=j.state;$('#steps').hidden=$('#keys').hidden=s!=='setup';$('#login').hidden=s==='setup'}
$('#save').onclick=e=>act(e.target,async()=>{await post('/connect/save',{app_key:$('#k').value,app_secret:$('#s').value,callback:$('#cb').value});$('#k').value=$('#s').value=''});
$('#go').onclick=e=>{const w=window.open('about:blank','_blank');act(e.target,async()=>{try{const j=await post('/connect/login');if(w){w.opener=null;w.location.href=j.url}else location.href=j.url}catch(x){if(w)w.close();throw x}})};
$('#fin').onclick=e=>act(e.target,async()=>{await post('/connect/finish',{url:$('#u').value});$('#u').value=''});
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
            return cc.send(self, 200, cc.page("Connect Charles Schwab", BODY, SCRIPT), "text/html")
        parts = [p for p in u.path.split("/") if p]
        try:
            if parts[:1] != ["api"] or len(parts) < 2:
                return self.send_json(404, {"error": "not found"})
            ep, sym = parts[1], urllib.parse.unquote("/".join(parts[2:])).strip().upper()
            st = status()
            if ep == "health":
                return self.send_json(200, st)
            if not st["ok"]:
                raise NeedLogin(st["message"])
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
        except NeedLogin as e:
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
            elif self.path == "/connect/login":
                if not CFG.get("app_key"):
                    raise ValueError("Save your key first.")
                return cc.send(self, 200, {"url": login_url()})
            elif self.path == "/connect/finish":
                if not CFG.get("app_key"):
                    raise ValueError("Save your key first.")
                finish_login(str(d.get("url", "")))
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
        log(f"Schwab proxy is ALREADY RUNNING on port {PORT}.")
        sys.exit(1)
    log(f"Schwab proxy running on http://localhost:{PORT}  (setup page: http://localhost:{PORT}/connect)")
    if "--open" in sys.argv and not status()["ok"]:
        import webbrowser
        webbrowser.open(f"http://localhost:{PORT}/connect")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("stopped")


if __name__ == "__main__":
    main()
