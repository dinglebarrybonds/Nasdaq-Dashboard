"""Shared by the Webull and Schwab proxies: where keys are kept, and the local "Connect" page.

Keys and sign-in tokens are saved only on this computer, in NQ_DATA_DIR (set by the desktop app)
or in the ".nq-dashboard" folder of your user folder. On Windows they are encrypted for your
Windows user (DPAPI), so the file is useless on another computer or account.
"""
import base64
import hmac
import json
import os
import secrets
import sys

DATA_DIR = os.environ.get("NQ_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".nq-dashboard")
PAGE_TOKEN = secrets.token_urlsafe(32)   # new on every start; the page must send it back with each change


# ---------------- encrypted storage ----------------
def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src, dst = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):   # 1 = never show a prompt
        raise OSError("Windows could not " + ("encrypt" if protect else "decrypt") + " the saved keys")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(dst.pbData, ctypes.c_void_p))


def _path(name):
    return os.path.join(DATA_DIR, name + ".dat")


def save_secret(name, obj):
    os.makedirs(DATA_DIR, exist_ok=True)
    raw = json.dumps(obj).encode("utf-8")
    if sys.platform == "win32":
        raw = b"dpapi:" + base64.b64encode(_dpapi(raw, True))
    tmp = _path(name) + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    os.replace(tmp, _path(name))


def load_secret(name):
    """The saved dict, or {} when nothing usable is saved."""
    try:
        with open(_path(name), "rb") as f:
            raw = f.read()
        if raw.startswith(b"dpapi:"):
            raw = _dpapi(base64.b64decode(raw[6:]), False)
        return json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        return {}


# ---------------- local page ----------------
def host_ok(handler, port):
    """Only answer when the address bar really says this computer (blocks DNS-rebinding sites)."""
    return handler.headers.get("Host", "") in (f"localhost:{port}", f"127.0.0.1:{port}")


def post_ok(handler, port):
    """A change is accepted only from our own page: right host, right origin, right page token."""
    return (host_ok(handler, port)
            and handler.headers.get("Origin", "") == "http://" + handler.headers.get("Host", "")
            and hmac.compare_digest(handler.headers.get("X-Connect-Token", "").encode(), PAGE_TOKEN.encode()))


def read_json(handler, limit=20000):
    n = int(handler.headers.get("Content-Length") or 0)
    if not 0 < n <= limit:
        raise ValueError("empty or oversized request")
    obj = json.loads(handler.rfile.read(n).decode("utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("bad request")
    return obj


def send(handler, code, body, ctype="application/json"):
    """Reply for the connect page. Deliberately has no Access-Control-Allow-Origin header."""
    if not isinstance(body, (bytes, str)):
        body = json.dumps(body)
    if isinstance(body, str):
        body = body.encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", ctype + "; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Frame-Options", "DENY")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "same-origin")
    handler.send_header("Content-Security-Policy",
                        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
    handler.end_headers()
    handler.wfile.write(body)


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>__TITLE__</title><style>
body{margin:0;background:#0b0f16;color:#dbe2ec;font:15px/1.55 "Segoe UI",system-ui,sans-serif}
main{max-width:680px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:24px;margin:0 0 4px;color:#fff}h2{font-size:16px;margin:0 0 8px;color:#fff}
.card{background:#141b26;border:1px solid #273244;border-radius:8px;padding:16px 18px;margin-top:16px}
#status{border-left:5px solid #64748b;font-weight:600}#status.ready{border-color:#22c55e}#status.wait{border-color:#eab308}#status.error{border-color:#ef4444}
ol{margin:0;padding-left:20px}li{margin:5px 0}a{color:#6fb1ff}
label{display:block;margin-top:10px;font-weight:600}
input,select{box-sizing:border-box;width:100%;margin-top:4px;padding:9px 10px;background:#0b0f16;color:#fff;border:1px solid #3a475c;border-radius:5px;font:14px Consolas,monospace}
button{margin-top:14px;padding:9px 18px;border:0;border-radius:5px;background:#2f74e0;color:#fff;font:600 14px "Segoe UI",sans-serif;cursor:pointer}
button.plain{background:#273244}button:disabled{opacity:.5;cursor:default}
:focus-visible{outline:2px solid #9cc7ff;outline-offset:2px}.dim{color:#96a3b5;font-size:13px}code{background:#0b0f16;padding:1px 6px;border-radius:4px;user-select:all}
[hidden]{display:none!important}
</style></head><body><main><h1>__TITLE__</h1><div class="dim">This page runs on your own computer. Never paste your keys into a chat or email.</div>
<div id="status" class="card" role="status">Checking…</div>
__BODY__
<div class="card" id="offCard" hidden><button class="plain" id="off" style="margin-top:0">Disconnect and delete saved keys</button></div>
</main><script>
const $=s=>document.querySelector(s),TOKEN=__TOKEN__;
async function post(path,obj){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Connect-Token':TOKEN},body:JSON.stringify(obj||{})});
  let j={};try{j=await r.json()}catch(e){}if(!r.ok)throw new Error(r.status===403?'This page is out of date. Reload it and try again.':(j.error||'HTTP '+r.status));return j}
function say(cls,msg){const e=$('#status');e.className='card '+cls;if(e.textContent!==msg)e.textContent=msg}
let hold=0;
async function poll(){try{const j=await(await fetch('/api/health',{cache:'no-store'})).json();
  if(Date.now()>hold)say(j.state==='ready'?'ready':j.state==='error'?'error':'wait',j.message||j.state);
  $('#offCard').hidden=j.state==='setup';show(j)}catch(e){say('error','The helper program is not running. Reopen the Nasdaq Dashboard.')}}
async function act(btn,fn){btn.disabled=true;try{await fn();hold=0}catch(e){say('error',e.message);hold=Date.now()+12000}btn.disabled=false;poll()}
$('#off').onclick=e=>{if(confirm('Delete the saved keys from this computer?'))act(e.target,()=>post('/connect/forget'))};
__SCRIPT__
poll();setInterval(poll,3000);
</script></body></html>"""


def page(title, body, script):
    return (PAGE.replace("__TITLE__", title).replace("__BODY__", body)
            .replace("__SCRIPT__", script).replace("__TOKEN__", json.dumps(PAGE_TOKEN)))
