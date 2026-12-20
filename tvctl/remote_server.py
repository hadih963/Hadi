#!/usr/bin/env python3
"""
remote_server.py — a phone/laptop web remote for the paired Philips TV.

Run it on the laptop (after pairing with philips_tv.py):
    python3 remote_server.py
Then open the printed URL on your phone (same WiFi). Big touch buttons: D-pad, OK,
Back, Home, volume, mute, play/pause, power. It reuses the saved pairing in tv_creds.json.

Stdlib only — no install needed beyond python3-requests (already used for pairing).
"""
import json, socket, sys, time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
import requests

import philips_tv as tv   # reuse load()/base()/api() and the saved credentials

PORT = 8099
DASHBOARD = Path(__file__).with_name("dashboard.html")

# Weather (Open-Meteo, free, no key). Default Amsterdam. Cached 10 min.
WX = {"lat": 52.3676, "lon": 4.9041, "city": "Amsterdam"}
_wx_cache = {"at": 0, "data": None}
_WMO = {0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Fog",
        51: "Drizzle", 53: "Drizzle", 55: "Drizzle", 61: "Rain", 63: "Rain", 65: "Heavy rain",
        71: "Snow", 73: "Snow", 75: "Snow", 80: "Showers", 81: "Showers", 82: "Showers",
        95: "Thunderstorm", 96: "Thunderstorm", 99: "Thunderstorm"}

def get_weather():
    if _wx_cache["data"] and time.time() - _wx_cache["at"] < 600:
        return _wx_cache["data"]
    r = requests.get("https://api.open-meteo.com/v1/forecast",
                     params={"latitude": WX["lat"], "longitude": WX["lon"], "current": "temperature_2m,weather_code"},
                     timeout=8).json()
    c = r["current"]
    data = {"temp": c["temperature_2m"], "label": _WMO.get(c["weather_code"], "—"), "city": WX["city"]}
    _wx_cache.update(at=time.time(), data=data)
    return data

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>TV Remote</title><style>
:root{--bg:#0a0d12;--panel:#161b26;--line:#273040;--txt:#eef2f8;--accent:#7cc4ff}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent;user-select:none}
body{margin:0;background:var(--bg);color:var(--txt);font:16px system-ui,sans-serif;
padding:16px;max-width:460px;margin:0 auto}
h1{font-size:18px;font-weight:600;text-align:center;margin:4px 0 14px}
.row{display:flex;gap:12px;margin:12px 0}
button{flex:1;background:var(--panel);color:var(--txt);border:1px solid var(--line);
border-radius:16px;padding:0;height:60px;font-size:18px;font-weight:600}
button:active{background:var(--accent);color:#04121f}
.dpad{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:14px 0}
.dpad button{height:76px;font-size:26px}
.ok{background:#1d3650;border-color:var(--accent)}
.sp{visibility:hidden}
.pow{background:#3a1416;border-color:#e5484d;color:#ff9b9e}
.toast{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);background:#0f1724;
border:1px solid var(--line);padding:8px 16px;border-radius:999px;opacity:0;transition:.2s;font-size:14px}
.toast.on{opacity:1}
small{color:#8893a6}
</style></head><body>
<h1>TV Remote</h1>

<div class=row>
 <button class=pow onclick="k('Standby')">⏻ Power</button>
 <button onclick="k('Home')">⌂ Home</button>
 <button onclick="k('Back')">↩ Back</button>
</div>

<div class=dpad>
 <button class=sp></button><button onclick="k('CursorUp')">▲</button><button class=sp></button>
 <button onclick="k('CursorLeft')">◀</button><button class=ok onclick="k('Confirm')">OK</button><button onclick="k('CursorRight')">▶</button>
 <button class=sp></button><button onclick="k('CursorDown')">▼</button><button class=sp></button>
</div>

<div class=row>
 <button onclick="k('VolumeDown')">🔉 −</button>
 <button onclick="k('Mute')">🔇</button>
 <button onclick="k('VolumeUp')">🔊 +</button>
</div>
<div class=row>
 <button onclick="k('Rewind')">⏪</button>
 <button onclick="k('PlayPause')">⏯</button>
 <button onclick="k('FastForward')">⏩</button>
</div>
<div class=row>
 <button onclick="k('Source')">⇄ Source</button>
 <button onclick="k('Options')">⚙ Options</button>
 <button onclick="getVol()">🔈 Vol?</button>
</div>

<div class=toast id=t></div>
<script>
function toast(m){var t=document.getElementById('t');t.textContent=m;t.className='toast on';
 clearTimeout(window._tt);window._tt=setTimeout(()=>t.className='toast',1200)}
async function k(name){
 try{const r=await fetch('/api/key',{method:'POST',headers:{'content-type':'application/json'},
  body:JSON.stringify({name})});toast(r.ok?name:'failed: '+name)}
 catch(e){toast('offline')}
}
async function getVol(){try{const r=await fetch('/api/volume');const v=await r.json();
 toast('Vol '+(v.current??'?')+(v.muted?' (muted)':''))}catch(e){toast('no volume')}}
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            return self._send(200, DASHBOARD.read_bytes(), "text/html; charset=utf-8")
        if path == "/remote":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if path == "/api/volume":
            try:
                return self._send(200, json.dumps(tv.api(cfg, "GET", "audio/volume")))
            except Exception as e:
                return self._send(502, json.dumps({"error": str(e)}))
        if path == "/api/weather":
            try:
                return self._send(200, json.dumps(get_weather()))
            except Exception as e:
                return self._send(502, json.dumps({"error": str(e)}))
        self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            if path == "/api/key":
                name = self._body().get("name", "")
                if not name.isalnum():
                    return self._send(400, json.dumps({"error": "bad key"}))
                tv.api(cfg, "POST", "input/key", {"key": name})
                return self._send(200, json.dumps({"ok": True}))
            if path == "/api/launch":
                # Direct app-launch is blocked on this Philips TV; send the TV Home as a fallback
                # so it at least reacts. On an Android/Google TV box this endpoint will deep-link.
                try:
                    tv.api(cfg, "POST", "input/key", {"key": "Home"})
                except Exception:
                    pass
                return self._send(200, json.dumps({"ok": False, "reason": "launch not supported on this TV"}))
            self._send(404, json.dumps({"error": "not found"}))
        except Exception as e:
            self._send(502, json.dumps({"error": str(e)}))


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80)); return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    cfg = tv.load()
    if not cfg.get("user"):
        sys.exit("Not paired. Run:  python3 philips_tv.py --host <TV_IP> pair")
    ip = lan_ip()
    print(f"Dashboard:  http://{ip}:{PORT}/        (full-screen home — open on the TV/box or laptop)")
    print(f"Remote:     http://{ip}:{PORT}/remote  (phone remote)")
    print("Ctrl+C to stop.")
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
