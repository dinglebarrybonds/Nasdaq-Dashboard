"""
Yahoo proxy for the Nasdaq Dashboard.
Standard library only. Runs on http://localhost:3002

Endpoints
  GET /api/health
  GET /api/history/{SYM}?bars=300            daily closes (/VX = VIX futures, from Cboe)
  GET /api/intraday/{SYM}?bars=400&tf=2      tf-minute closes + key levels
  GET /api/hourly/{SYM}?bars=250&tf=1h       OHLCV candles (1m 5m 15m 30m 1h 4h 1d 1w)
  GET /api/weights                           Nasdaq-100 index weights, read once a day
  GET /api/news?limit=60                     RSS headlines (feeds in config.json)
  GET /api/sentiment                         Stocktwits sentiment (symbols in config.json)
"""
import html
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 3002
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(HERE, "cache")
CONFIG_PATH = os.path.join(HERE, "config.json")
SENT_HIST_PATH = os.path.join(HERE, "sentiment-history.json")
os.makedirs(CACHE_DIR, exist_ok=True)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

SYMBOL_MAP = {
    "/NQ": "NQ=F", "/ES": "ES=F", "/RTY": "RTY=F", "/YM": "YM=F",
    "/CL": "CL=F", "/GC": "GC=F", "/ZN": "ZN=F", "/DX": "DX-Y.NYB",
    "$VIX": "^VIX",
}

TTL_DAILY = 300
TTL_INTRA = 30
TTL_NEWS = 300
TTL_SENT = 300

_yahoo_sem = threading.Semaphore(6)
_cache = {}
_cache_lock = threading.Lock()


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        log(f"config.json problem ({e}); using defaults")
        return {"feeds": [], "sentiment": ["SPY", "QQQ", "IWM", "DIA", "NVDA", "TSLA"]}


def cache_get(key, ttl):
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    return None


def cache_put(key, val):
    with _cache_lock:
        _cache[key] = (time.time(), val)


def http_get(url, timeout=15, headers=None):
    h = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    last = None
    for attempt in range(2):  # retry once
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 404):
                break
        except Exception as e:
            last = e
        time.sleep(0.6)
    raise last


def yahoo_symbol(sym):
    sym = urllib.parse.unquote(sym).strip().upper()
    return SYMBOL_MAP.get(sym, sym)


def yahoo_chart(ysym, rng, interval, prepost=False):
    q = urllib.parse.urlencode({"range": rng, "interval": interval,
                                "includePrePost": "true" if prepost else "false"})
    path = f"/v8/finance/chart/{urllib.parse.quote(ysym)}?{q}"
    err = None
    with _yahoo_sem:
        for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
            try:
                raw = http_get("https://" + host + path)
                data = json.loads(raw)
                res = (data.get("chart") or {}).get("result")
                if not res:
                    e = (data.get("chart") or {}).get("error") or {}
                    raise ValueError(e.get("description") or "no result")
                return res[0]
            except Exception as e:
                err = e
    raise err


def rows_from_chart(res):
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    o, h, l, c, v = (q.get(k) or [] for k in ("open", "high", "low", "close", "volume"))
    out = []
    for i, t in enumerate(ts):
        ci = c[i] if i < len(c) else None
        if ci is None:
            continue
        oi = o[i] if i < len(o) and o[i] is not None else ci
        hi = h[i] if i < len(h) and h[i] is not None else max(oi, ci)
        li = l[i] if i < len(l) and l[i] is not None else min(oi, ci)
        vi = v[i] if i < len(v) and v[i] is not None else 0
        out.append({"t": t * 1000, "o": oi, "h": hi, "l": li, "c": ci, "v": vi})
    return out


# ---------- US Eastern time without tzdata ----------
def _nth_sunday(year, month, n):
    d = datetime(year, month, 1)
    first = d + timedelta(days=(6 - d.weekday()) % 7)
    return first + timedelta(weeks=n - 1)


def et_offset_hours(utc_dt):
    y = utc_dt.year
    start = _nth_sunday(y, 3, 2).replace(hour=7)   # 2 AM EST = 07:00 UTC
    end = _nth_sunday(y, 11, 1).replace(hour=6)    # 2 AM EDT = 06:00 UTC
    naive = utc_dt.replace(tzinfo=None)
    return -4 if start <= naive < end else -5


def to_et(ms):
    u = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return (u + timedelta(hours=et_offset_hours(u))).replace(tzinfo=None)


# ---------- daily history ----------
def get_history(sym, bars):
    if sym.strip().upper() == "/VX":
        return get_vx_history(bars)
    ysym = yahoo_symbol(sym)
    key = f"hist:{ysym}"
    hit = cache_get(key, TTL_DAILY)
    if hit is None:
        disk = os.path.join(CACHE_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", ysym) + ".json")
        try:
            res = yahoo_chart(ysym, "2y", "1d")
            rows = rows_from_chart(res)
            if not rows:
                raise ValueError("empty")
            hit = {"closes": [r["c"] for r in rows], "lastT": rows[-1]["t"]}
            cache_put(key, hit)
            with open(disk, "w", encoding="utf-8") as f:
                json.dump(hit, f)
        except Exception:
            if os.path.exists(disk):  # stale disk copy beats nothing
                with open(disk, "r", encoding="utf-8") as f:
                    hit = json.load(f)
                hit["stale"] = True
                log(f"  {ysym}: Yahoo failed, served disk cache")
            else:
                raise
    return {"closes": hit["closes"][-bars:], "lastT": hit["lastT"], "stale": hit.get("stale", False)}


def get_histories(syms, bars):
    """Daily closes for many symbols at once: Yahoo sends up to 20 per request, so 110 symbols take about 6
    requests instead of 110. Anything the batch misses is fetched one at a time, as /history does."""
    out, errors, need = {}, {}, {}
    for s in syms:
        ys = yahoo_symbol(s)
        hit = None if s.strip().upper() == "/VX" else cache_get(f"hist:{ys}", TTL_DAILY)
        if hit:
            out[s] = {"closes": hit["closes"][-bars:], "lastT": hit["lastT"], "stale": hit.get("stale", False)}
        elif s.strip().upper() != "/VX":
            need.setdefault(ys, []).append(s)

    def batch(chunk):
        q = urllib.parse.urlencode({"symbols": ",".join(chunk), "range": "2y", "interval": "1d"})
        with _yahoo_sem:
            for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
                try:
                    return json.loads(http_get(f"https://{host}/v8/finance/spark?{q}"))
                except Exception:
                    pass
        return {}

    keys = list(need)
    with ThreadPoolExecutor(4) as ex:
        for data in ex.map(batch, [keys[i:i + 20] for i in range(0, len(keys), 20)]):
            for ys, d in (data or {}).items():
                if ys not in need or not isinstance(d, dict):
                    continue
                rows = [(t, c) for t, c in zip(d.get("timestamp") or [], d.get("close") or []) if c is not None]
                if len(rows) < 2:
                    continue
                hit = {"closes": [c for _, c in rows], "lastT": rows[-1][0] * 1000}
                cache_put(f"hist:{ys}", hit)
                for s in need.pop(ys):
                    out[s] = {"closes": hit["closes"][-bars:], "lastT": hit["lastT"], "stale": False}
    rest = [s for l in need.values() for s in l]   # /VX (slow Cboe file) is left out: ask /history for it, so it does not hold up the rest

    def one(s):
        try:
            out[s] = get_history(s, bars)
        except Exception as e:
            errors[s] = str(e)
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(one, rest))
    return {"results": out, "errors": errors, "batched": len(syms) - len(rest)}


# ---------- VIX futures (Yahoo has no history for them; Cboe publishes each contract's daily settlements) ----------
VX_URL = "https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VX/VX_%s.csv"


def vx_expiry(year, month):
    """Wednesday 30 days before the third Friday of the following month (a holiday can make it a day earlier)."""
    y, m = (year + 1, 1) if month == 12 else (year, month + 1)
    first = datetime(y, m, 1)
    third_friday = first + timedelta(days=(4 - first.weekday()) % 7 + 14)
    return third_friday - timedelta(days=30)


def vx_contract(year, month, today):
    """(expiry 'YYYY-MM-DD', {trade date: settlement}). Expired contracts never change, so they stay on disk."""
    exp = vx_expiry(year, month)
    err = None
    for d in (exp, exp - timedelta(days=1)):
        day = d.strftime("%Y-%m-%d")
        disk = os.path.join(CACHE_DIR, f"VX_{day}.json")
        if os.path.exists(disk):
            with open(disk, "r", encoding="utf-8") as f:
                return day, json.load(f)
        try:
            raw = http_get(VX_URL % day).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code not in (403, 404):
                raise
            err = e
            continue
        rows = {}
        for line in raw.splitlines():
            f = line.split(",")
            if len(f) > 6 and re.match(r"\d{4}-\d\d-\d\d$", f[0]):
                try:
                    v = float(f[6])
                except ValueError:
                    continue
                if v > 0:
                    rows[f[0]] = v
        if not rows:
            raise ValueError("no settlements in the Cboe file")
        if day < (today - timedelta(days=5)).strftime("%Y-%m-%d"):
            with open(disk, "w", encoding="utf-8") as fh:
                json.dump(rows, fh)
        return day, rows
    raise err


def get_vx_history(bars):
    """Front-month VIX futures: each contract is used until the day before it expires."""
    hit = cache_get("vx", 900)
    if hit is None:
        now = to_et(int(time.time() * 1000))
        today = datetime(now.year, now.month, now.day)
        key = today.strftime("%Y-%m-%d")
        y, m = today.year, today.month
        if vx_expiry(y, m) <= today:
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        label = datetime(y, m, 1).strftime("%b %Y")
        months = []
        for _ in range(16):
            months.append((y, m))
            y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        months.reverse()
        days, start, rows = [], None, {}
        for ym in months:
            exp, rows = vx_contract(ym[0], ym[1], today)
            if start:
                days += [(d, rows[d]) for d in sorted(rows) if start <= d < exp]
            start = exp
        if len(days) > 1 and days[-2][0] in rows:
            days[-2] = (days[-2][0], rows[days[-2][0]])   # the day's change always compares the same contract
        # During the trading day Cboe's file still ends yesterday; add today's delayed price from Yahoo.
        try:
            meta = yahoo_chart("^VXIND1", "1d", "1d")["meta"]
            t = to_et(int(meta["regularMarketTime"]) * 1000).strftime("%Y-%m-%d")
            if t == key and t > days[-1][0]:
                days.append((t, float(meta["regularMarketPrice"])))
        except Exception as e:
            log(f"  /VX: no price for today yet ({e})")
        last = datetime.strptime(days[-1][0], "%Y-%m-%d").replace(hour=20, tzinfo=timezone.utc)
        hit = {"closes": [v for _, v in days], "lastT": int(last.timestamp() * 1000), "contract": label}
        cache_put("vx", hit)
    return {**hit, "closes": hit["closes"][-bars:], "stale": False}


def get_vx_candles(bars):
    """Daily open/high/low/close of the front-month VIX future, from Cboe's file for that contract."""
    hit = cache_get("vxc", 900)
    if hit is None:
        now = to_et(int(time.time() * 1000))
        y, m = now.year, now.month
        if vx_expiry(y, m) <= datetime(now.year, now.month, now.day):
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        exp, raw = vx_expiry(y, m), None
        for d in (exp, exp - timedelta(days=1)):
            try:
                raw = http_get(VX_URL % d.strftime("%Y-%m-%d")).decode("utf-8", "replace")
                break
            except urllib.error.HTTPError as e:
                if e.code not in (403, 404):
                    raise
        hit = []
        for line in (raw or "").splitlines():
            f = line.split(",")
            if len(f) > 6 and re.match(r"\d{4}-\d\d-\d\d$", f[0]):
                try:
                    o, h, l, c = (float(x) for x in f[2:6])
                except ValueError:
                    continue
                if min(o, h, l, c) > 0:
                    t = datetime.strptime(f[0], "%Y-%m-%d").replace(hour=20, tzinfo=timezone.utc)
                    hit.append({"t": int(t.timestamp() * 1000), "o": o, "h": h, "l": l, "c": c, "v": 0})
        if not hit:
            raise ValueError("no VIX futures candles in the Cboe file")
        cache_put("vxc", hit)
    return {"candles": hit[-bars:], "source": "cboe"}


# ---------- intraday ----------
def one_minute_rows(ysym):
    key = f"1m:{ysym}"
    hit = cache_get(key, TTL_INTRA)
    if hit is None:
        hit = rows_from_chart(yahoo_chart(ysym, "5d", "1m", prepost=True))
        cache_put(key, hit)
    return hit


def aggregate(rows, sec):
    out = []
    cur = None
    for r in rows:
        b = (r["t"] // 1000 // sec) * sec * 1000
        if cur is None or cur["t"] != b:
            if cur:
                out.append(cur)
            cur = dict(r)
            cur["t"] = b
        else:
            cur["h"] = max(cur["h"], r["h"])
            cur["l"] = min(cur["l"], r["l"])
            cur["c"] = r["c"]
            cur["v"] += r["v"]
    if cur:
        out.append(cur)
    return out


def _vwap(rows):
    pv = vv = 0.0
    for r in rows:
        w = r["v"] if r["v"] else 1
        pv += (r["h"] + r["l"] + r["c"]) / 3 * w
        vv += w
    return pv / vv if vv else None


def compute_levels(rows):
    """Key levels from 1-minute rows. Times in US Eastern."""
    if not rows:
        return {}
    tagged = []
    for r in rows:
        et = to_et(r["t"])
        mins = et.hour * 60 + et.minute
        tagged.append((r, et.date(), mins))
    last_dt = to_et(rows[-1]["t"])
    tday = last_dt.date()
    if last_dt.hour >= 18:
        tday = tday + timedelta(days=1)
    rth = lambda m: 570 <= m < 960  # 9:30 - 16:00
    rth_dates = sorted({d for _, d, m in tagged if rth(m)})
    prev = [d for d in rth_dates if d < tday]
    lv = {}
    if prev:
        pd = prev[-1]
        prow = [r for r, d, m in tagged if d == pd and rth(m)]
        lv["pdh"] = max(r["h"] for r in prow)
        lv["pdl"] = min(r["l"] for r in prow)
        lv["pdc"] = prow[-1]["c"]
        on = [r for r, d, m in tagged
              if (d == pd and m >= 960) or (pd < d < tday) or (d == tday and m < 570)]
    else:
        on = [r for r, d, m in tagged if d == tday and m < 570]
    if on:
        lv["onh"] = max(r["h"] for r in on)
        lv["onl"] = min(r["l"] for r in on)
        lv["onv"] = _vwap(on)
    today_rth = [r for r, d, m in tagged if d == tday and rth(m)]
    orr = [r for r, d, m in tagged if d == tday and 570 <= m < 600]
    if orr and to_et(today_rth[-1]["t"]).hour * 60 + to_et(today_rth[-1]["t"]).minute >= 599:
        lv["orh"] = max(r["h"] for r in orr)
        lv["orl"] = min(r["l"] for r in orr)
    if today_rth:
        lv["vwap"] = _vwap(today_rth)
    return {k: round(v, 4) for k, v in lv.items() if v is not None}


def get_intraday(sym, bars, tf):
    ysym = yahoo_symbol(sym)
    rows = one_minute_rows(ysym)
    if not rows:
        raise ValueError("no intraday data")
    cand = aggregate(rows, tf * 60)[-bars:]
    return {"closes": [c["c"] for c in cand], "lastT": cand[-1]["t"],
            "levels": compute_levels(rows), "tf": tf}


# ---------- candles for levels charts ----------
TF_PLAN = {
    "1m": ("5d", "1m", 60), "5m": ("1mo", "5m", 300), "15m": ("1mo", "15m", 900),
    "30m": ("1mo", "30m", 1800), "1h": ("6mo", "60m", 3600),
    "4h": ("2y", "60m", 14400), "1d": ("2y", "1d", None), "1w": ("5y", "1wk", None),
}


def merge_weeks(rows):
    """Yahoo adds the latest day as an extra row after the current week; fold it into that week."""
    out = []
    for r in rows:
        d = to_et(r["t"])
        monday = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
        if out and out[-1][0] == monday:
            w = out[-1][1]
            w["h"], w["l"], w["c"] = max(w["h"], r["h"]), min(w["l"], r["l"]), r["c"]
        else:
            out.append((monday, dict(r)))
    return [r for _, r in out]


def get_hourly(sym, bars, tf):
    tf = tf.lower()
    if tf == "d":
        tf = "1d"
    if tf not in TF_PLAN:
        raise ValueError(f"bad tf {tf}")
    if tf == "1d" and urllib.parse.unquote(sym).strip().upper() == "/VX":
        return get_vx_candles(bars)
    ysym = yahoo_symbol(sym)
    rng, interval, agg = TF_PLAN[tf]
    key = f"c:{ysym}:{tf}"
    ttl = TTL_INTRA if tf in ("1m", "5m") else (TTL_DAILY if tf in ("1d", "1w") else 120)
    hit = cache_get(key, ttl)
    if hit is None:
        rows = rows_from_chart(yahoo_chart(ysym, rng, interval, prepost=False))
        if tf == "4h":
            rows = aggregate(rows, 14400)
        if tf == "1w":
            rows = merge_weeks(rows)
        hit = rows
        cache_put(key, hit)
    return {"candles": hit[-bars:], "source": "yahoo"}


# ---------- Nasdaq-100 index weights ----------
# The index uses its own capped weights, not plain market cap. Invesco publishes the holdings of QQQ, the fund that
# tracks the index, once a day. Read once per day (the day turns at 8 AM ET) and kept on disk.
WEIGHTS_URL = ("https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/QQQ/holdings/fund"
               "?idType=ticker&interval=monthly&productType=ETF")
WEIGHTS_PATH = os.path.join(CACHE_DIR, "weights.json")
SAME_COMPANY = {"GOOG": "GOOGL"}   # two share classes count as one company
_weights_lock = threading.Lock()


def get_weights():
    day = (to_et(int(time.time() * 1000)) - timedelta(hours=8)).date().isoformat()
    with _weights_lock:
        saved = None
        try:
            with open(WEIGHTS_PATH, encoding="utf-8") as fh:
                saved = json.load(fh)
        except Exception:
            pass
        if saved and saved.get("checked") == day:
            return saved
        try:
            data = json.loads(http_get(WEIGHTS_URL))
            got, names = {}, {}
            for h in data["holdings"]:
                sym, w = h.get("ticker"), h.get("percentageOfTotalNetAssets")
                if not sym or not w or w <= 0 or h.get("securityTypeCode") in ("CURR", "CURRCOL", "IFUT", "SYN"):
                    continue
                sym = SAME_COMPANY.get(sym, sym)
                got[sym] = got.get(sym, 0) + w
                names.setdefault(sym, html.unescape(h.get("issuerName") or sym))
            if len(got) < 90 or not 95 <= sum(got.values()) <= 102:
                raise ValueError(f"weights look wrong ({len(got)} companies, {sum(got.values()):.1f}%)")
            out = {"checked": day, "date": data["effectiveDate"], "source": "Invesco QQQ holdings",
                   "items": [[k, round(v, 4), names[k]] for k, v in sorted(got.items(), key=lambda x: -x[1])]}
            with open(WEIGHTS_PATH, "w", encoding="utf-8") as fh:
                json.dump(out, fh)
            return out
        except Exception as e:
            if saved:
                log(f"  weights: {str(e)[:100]}; using the ones from {saved.get('date')}")
                return saved
            raise


# ---------- news ----------
def _strip_html(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"&nbsp;|&#160;", " ", s)
    s = s.replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'").replace("&apos;", "'")
    return re.sub(r"\s+", " ", s).strip()


def _parse_date(s):
    if not s:
        return None
    try:
        return int(parsedate_to_datetime(s).timestamp() * 1000)
    except Exception:
        pass
    try:
        d = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)   # feeds without a zone (Investing.com) use GMT
        return int(d.timestamp() * 1000)
    except Exception:
        return None


def fetch_feed(feed):
    raw = http_get(feed["url"], timeout=12)
    root = ET.fromstring(raw)
    items = []
    for it in root.iter():
        tag = it.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        def get(*names):
            # note: an XML element with no children is "falsy", so test against None explicitly
            for name in names:
                el = next((c for c in it if c.tag.split("}")[-1] == name), None)
                if el is not None:
                    return el
            return None
        title = get("title")
        link = get("link")
        href = None
        if link is not None:
            href = (link.text or "").strip() or link.get("href")
        pub = get("pubDate", "published", "updated", "date")
        desc = get("description", "summary")
        t = _strip_html(title.text if title is not None else "")
        if not t:
            continue
        items.append({"title": t, "link": href or "", "source": feed["name"],
                      "published": _parse_date(pub.text if pub is not None else None),
                      "summary": _strip_html(desc.text if desc is not None else "")[:300]})
    return items


def get_news(limit):
    hit = cache_get("news", TTL_NEWS)
    if hit is None:
        feeds = load_config().get("feeds", [])
        results, status = [], []
        lock = threading.Lock()

        def work(f):
            try:
                its = fetch_feed(f)
                with lock:
                    results.extend(its)
                    status.append({"name": f["name"], "ok": True, "error": None, "count": len(its)})
            except Exception as e:
                with lock:
                    status.append({"name": f["name"], "ok": False, "error": str(e)[:120]})
                log(f"  feed failed: {f['name']}: {e}")

        th = [threading.Thread(target=work, args=(f,)) for f in feeds]
        for t in th:
            t.start()
        for t in th:
            t.join(20)
        seen, uniq = set(), []
        for it in sorted(results, key=lambda x: x["published"] or 0, reverse=True):
            k = re.sub(r"[^a-z0-9]", "", it["title"].lower())[:70]
            if k in seen:
                continue
            seen.add(k)
            uniq.append(it)
        hit = {"items": uniq, "feeds": status, "fetchedAt": int(time.time() * 1000)}
        cache_put("news", hit)
    return dict(hit, items=hit["items"][:limit])


# ---------- stocktwits sentiment ----------
_hist_lock = threading.Lock()


def st_get(path):
    raw = http_get("https://api.stocktwits.com/api/2/" + path, timeout=12,
                   headers={"Accept": "application/json"})
    return json.loads(raw)


def sentiment_for(sym):
    msgs = []
    data = st_get(f"streams/symbol/{urllib.parse.quote(sym)}.json")
    msgs.extend(data.get("messages") or [])
    cur = (data.get("cursor") or {})
    if cur.get("more") and cur.get("max"):
        try:
            d2 = st_get(f"streams/symbol/{urllib.parse.quote(sym)}.json?max={cur['max']}")
            msgs.extend(d2.get("messages") or [])
        except Exception:
            pass
    msgs = msgs[:60]
    bull = bear = 0
    times = []
    for m in msgs:
        s = (((m.get("entities") or {}).get("sentiment")) or {}).get("basic")
        if s == "Bullish":
            bull += 1
        elif s == "Bearish":
            bear += 1
        t = _parse_date(m.get("created_at"))
        if t:
            times.append(t)
    per_hour = None
    if len(times) >= 2:
        span_h = (max(times) - min(times)) / 3600000
        per_hour = round(len(times) / span_h, 1) if span_h > 0 else None
    top = sorted(msgs, key=lambda m: ((m.get("likes") or {}).get("total") or 0), reverse=True)[:4]
    tagged = bull + bear
    return {
        "symbol": sym, "count": len(msgs), "bull": bull, "bear": bear,
        "bullPct": round(100 * bull / tagged, 1) if tagged else None,
        "perHour": per_hour,
        "top": [{"user": (m.get("user") or {}).get("username"),
                 "body": (m.get("body") or "")[:280],
                 "likes": (m.get("likes") or {}).get("total") or 0,
                 "sentiment": (((m.get("entities") or {}).get("sentiment")) or {}).get("basic"),
                 "created": _parse_date(m.get("created_at"))} for m in top],
    }


def get_sentiment():
    hit = cache_get("sent", TTL_SENT)
    if hit is not None:
        return hit
    syms = load_config().get("sentiment", [])
    out, errors = [], []
    for s in syms:
        try:
            out.append(sentiment_for(s))
        except Exception as e:
            errors.append({"symbol": s, "error": str(e)[:120]})
            log(f"  stocktwits {s} failed: {e}")
    trending = []
    try:
        tr = st_get("trending/symbols.json")
        trending = [{"symbol": x.get("symbol"), "title": x.get("title")} for x in (tr.get("symbols") or [])][:30]
    except Exception as e:
        errors.append({"symbol": "trending", "error": str(e)[:120]})
    now = int(time.time() * 1000)
    with _hist_lock:
        try:
            with open(SENT_HIST_PATH, "r", encoding="utf-8") as f:
                hist = json.load(f)
        except Exception:
            hist = {}
        for s in out:
            if s["bullPct"] is None:
                continue
            arr = hist.setdefault(s["symbol"], [])
            if not arr or now - arr[-1][0] >= 15 * 60 * 1000:
                arr.append([now, s["bullPct"]])
        cutoff = now - 7 * 86400000
        hist = {k: [p for p in v if p[0] >= cutoff] for k, v in hist.items()}
        with open(SENT_HIST_PATH, "w", encoding="utf-8") as f:
            json.dump(hist, f)
    for s in out:
        s["history"] = hist.get(s["symbol"], [])
    hit = {"symbols": out, "trending": trending, "errors": errors, "fetchedAt": now}
    if out or trending:
        cache_put("sent", hit)
    return hit


# ---------- HTTP ----------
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
        try:
            if parts[:1] != ["api"] or len(parts) < 2:
                return self.send_json(404, {"error": "not found"})
            ep = parts[1]
            sym = urllib.parse.unquote("/".join(parts[2:])) if len(parts) > 2 else ""
            if ep == "health":
                out = {"ok": True, "source": "yahoo"}
            elif ep == "history":
                out = get_history(sym, int(q("bars", "300")))
            elif ep == "histories":
                out = get_histories([s for s in q("symbols", "").split(",") if s][:300], int(q("bars", "300")))
            elif ep == "intraday":
                out = get_intraday(sym, int(q("bars", "400")), int(q("tf", "2")))
            elif ep == "hourly":
                out = get_hourly(sym, int(q("bars", "250")), q("tf", "1h"))
            elif ep == "weights":
                out = get_weights()
            elif ep == "news":
                out = get_news(int(q("limit", "60")))
            elif ep == "sentiment":
                out = get_sentiment()
            else:
                return self.send_json(404, {"error": "unknown endpoint"})
            if ep != "health":
                log(f"{ep:9} {sym or '':8} ok  {int((time.time() - t0) * 1000)}ms")
            self.send_json(200, out)
        except Exception as e:
            log(f"FAILED {u.path}: {e}")
            self.send_json(502, {"error": str(e)})


def main():
    # Windows lets two programs share a port silently, so an old copy would keep answering.
    # Refuse to start a second copy instead.
    ThreadingHTTPServer.allow_reuse_address = (sys.platform != "win32")
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        log(f"Yahoo proxy is ALREADY RUNNING on port {PORT} (another window). Close the other window first, then run this again.")
        sys.exit(1)
    log(f"Yahoo proxy running on http://localhost:{PORT}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("stopped")


if __name__ == "__main__":
    main()
