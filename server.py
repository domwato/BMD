#!/usr/bin/env python3
"""
BMD CCU - a small web control panel for Blackmagic cameras.

Talks to the camera's Camera Control REST API (Pocket 4K/6K need firmware 8.6+,
connected with a USB-C to Ethernet adapter) and serves a browser UI.

    pip install aiohttp
    python server.py --camera 192.168.1.50        # or Pocket-Cinema-Camera-4K.local
    python server.py --mock                       # try the UI without a camera

Then open http://<this-machine>:8080 on any device on the network.
"""
import argparse
import asyncio
import json
import logging
import math
import mimetypes
import os
import pathlib
import sys
import threading

from aiohttp import (BasicAuth, ClientError, ClientSession, ClientTimeout,
                     TCPConnector, WSMsgType, web)

API = "/control/api/v1"
mimetypes.add_type("application/manifest+json", ".webmanifest")
# When frozen by PyInstaller, bundled files live in sys._MEIPASS.
HERE = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).resolve().parent))
log = logging.getLogger("ccu")

# ---------------------------------------------------------------- settings
CONFIG_DIR = pathlib.Path(os.environ.get("APPDATA") or pathlib.Path.home() / ".config") / "BMD-CCU"
CONFIG_FILE = CONFIG_DIR / "config.json"
DEFAULT_CONFIG = {"camera": "", "user": "", "password": "", "https": False, "mock": False,
                  "port": 8080, "bind": "0.0.0.0"}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(json.loads(CONFIG_FILE.read_text("utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), "utf-8")

# Properties we keep live in the UI (subscribed over the camera's websocket,
# or polled if the websocket isn't available).
WATCHED = [
    "/lens/iris", "/lens/focus", "/lens/zoom",
    "/video/iso", "/video/gain", "/video/whiteBalance", "/video/whiteBalanceTint",
    "/video/ndFilter", "/video/shutter", "/video/autoExposure",
    "/transports/0/record",
    "/camera/tallyStatus", "/camera/power",
    "/colorCorrection/lift", "/colorCorrection/gamma", "/colorCorrection/gain",
    "/colorCorrection/offset", "/colorCorrection/contrast", "/colorCorrection/color",
    "/colorCorrection/lumaContribution",
    "/system", "/system/product", "/presets/active",
]


def affected_property(path: str) -> str:
    """After a write, which property should be re-read to update the UI?"""
    if path.endswith("/doAuto") or path.endswith("/doAutoFocus"):
        return path.rsplit("/", 1)[0]
    if path in ("/transports/0/stop", "/transports/0/play"):
        return "/transports/0/record"
    return path


class Hub:
    """Holds the latest camera state and fans changes out to browsers."""

    def __init__(self, on_status=None):
        self.clients = set()
        self.state = {}
        self.connected = False
        self.info = "starting"
        self.on_status = on_status       # e.g. the tray icon, called as on_status(ok, info)

    async def reset(self):
        """Camera changed: drop old state and tell browsers to start over."""
        self.state = {}
        await self._send_all({"type": "snapshot", "state": {}, "connected": self.connected,
                              "info": self.info})

    async def _send_all(self, msg):
        data = json.dumps(msg)
        for ws in list(self.clients):
            try:
                await ws.send_str(data)
            except Exception:
                self.clients.discard(ws)

    async def update(self, prop, value):
        if self.state.get(prop) == value:
            return
        self.state[prop] = value
        await self._send_all({"type": "change", "property": prop, "value": value})

    async def set_connected(self, ok, info=""):
        if ok != self.connected or info != self.info:
            self.connected, self.info = ok, info
            log.info("camera %s: %s", "connected" if ok else "offline", info)
            if self.on_status:
                try:
                    self.on_status(ok, info)
                except Exception:
                    log.exception("status callback failed")
            await self._send_all({"type": "status", "connected": ok, "info": info})


class NullCamera:
    """Used until a camera address has been set."""

    def __init__(self, hub):
        self.hub = hub

    async def start(self):
        await self.hub.set_connected(False, "no camera set - open Settings")

    async def stop(self):
        pass

    async def after_write(self, path):
        pass

    async def request(self, method, path, body=None):
        return 503, {"error": "no camera configured - open Settings"}


class RealCamera:
    def __init__(self, hub, host, user=None, password=None, https=False):
        self.hub = hub
        self.base = f"{'https' if https else 'http'}://{host}{API}"
        self.ws_url = f"{'wss' if https else 'ws'}://{host}{API}/event/websocket"
        self.auth = BasicAuth(user, password or "") if user else None
        self.session = None
        self.task = None

    async def start(self):
        # ssl=False: the camera's self-signed certificate is accepted when --https is used.
        self.session = ClientSession(auth=self.auth, connector=TCPConnector(ssl=False))
        self.task = asyncio.create_task(self._run())

    async def stop(self):
        if self.task:
            self.task.cancel()
        if self.session:
            await self.session.close()

    async def request(self, method, path, body=None):
        kw = {"timeout": ClientTimeout(total=5)}
        if body is not None:
            kw["json"] = body
        try:
            async with self.session.request(method, self.base + path, **kw) as r:
                text = await r.text()
                try:
                    data = json.loads(text) if text else None
                except ValueError:
                    data = text
                return r.status, data
        except (ClientError, asyncio.TimeoutError) as e:
            return 502, {"error": f"camera unreachable: {e!r}"}

    async def refresh(self, path, delay=0.0):
        if delay:
            await asyncio.sleep(delay)
        status, data = await self.request("GET", path)
        if status == 200 and data is not None:
            await self.hub.update(path, data)

    async def after_write(self, path):
        prop = affected_property(path)
        delay = 0.6 if prop != path else 0.05   # auto WB / AF take a moment
        asyncio.create_task(self.refresh(prop, delay))
        if path == "/video/autoExposure":       # AE takes over (or releases) iris/shutter
            for p in ("/lens/iris", "/video/shutter"):
                asyncio.create_task(self.refresh(p, 0.3))
                asyncio.create_task(self.refresh(p, 1.5))

    async def _seed(self):
        await asyncio.gather(*(self.refresh(p) for p in WATCHED))

    async def _on_message(self, msg):
        d = msg.get("data") or {}
        action = d.get("action")
        if action == "propertyValueChanged" and d.get("property"):
            await self.hub.update(d["property"], d.get("value"))
        elif isinstance(d.get("values"), dict):        # subscribe response
            for k, v in d["values"].items():
                await self.hub.update(k, v)

    async def _run(self):
        while True:
            try:
                async with self.session.ws_connect(self.ws_url, heartbeat=10) as ws:
                    await self.hub.set_connected(True, "live (websocket)")
                    await self._seed()
                    # one property per message, as proven camera clients do: an unsupported
                    # property then can't make the camera reject the whole subscription
                    for prop in WATCHED:
                        await ws.send_json({"type": "request",
                                            "data": {"action": "subscribe", "properties": [prop]}})
                    async for msg in ws:
                        if msg.type == WSMsgType.TEXT:
                            try:
                                await self._on_message(json.loads(msg.data))
                            except ValueError:
                                pass
                        elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSED):
                            break
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.debug("websocket unavailable: %r", e)
            # Websocket dropped or unsupported: poll instead, and retry it next loop.
            status, _ = await self.request("GET", "/system/product")
            if status == 200:
                await self.hub.set_connected(True, "polling (websocket unavailable)")
                await self._seed()
            elif status in (401, 403):
                await self.hub.set_connected(False, "login rejected - check --user/--password")
            else:
                await self.hub.set_connected(False, "cannot reach camera")
            await asyncio.sleep(1.5)


class MockCamera:
    """Pretends to be a Pocket 4K so the UI can be developed without hardware."""

    F_MIN, F_MAX = 1.4, 22.0

    def __init__(self, hub):
        self.hub = hub
        self.s = {
            "/system/product": {"deviceName": "Pocket-Cinema-Camera-4K", "productName":
                                "Blackmagic Pocket Cinema Camera 4K (MOCK)", "softwareVersion": "mock"},
            "/system": {"codecFormat": {"codec": "BRaw:Q5", "container": ""},
                        "videoFormat": {"name": "4KDCI", "frameRate": "25", "width": 4096,
                                        "height": 2160, "interlaced": False}},
            "/lens/iris": self._iris(0.35),
            "/lens/iris/description": {"controllable": True,
                                       "apertureStop": {"min": self.F_MIN, "max": self.F_MAX}},
            "/lens/focus": {"normalised": 0.5},
            "/lens/focus/description": {"controllable": True},
            "/lens/zoom": {"focalLength": 25, "normalised": 0.2},
            "/lens/zoom/description": {"controllable": False},
            "/video/iso": {"iso": 400},
            "/video/supportedISOs": {"supportedISOs": [100, 125, 160, 200, 250, 320, 400, 500,
                                                       640, 800, 1000, 1250, 1600, 2000, 2500,
                                                       3200, 4000, 5000, 6400, 12800, 25600]},
            "/video/gain": {"gain": 0},
            "/video/supportedGains": {"supportedGains": [-12, -6, 0, 6, 12, 18, 24, 30, 36]},
            "/video/whiteBalance": {"whiteBalance": 5600},
            "/video/whiteBalance/description": {"whiteBalance": {"min": 2500, "max": 10000}},
            "/video/whiteBalanceTint": {"whiteBalanceTint": 0},
            "/video/whiteBalanceTint/description": {"whiteBalanceTint": {"min": -50, "max": 50}},
            "/video/shutter": {"shutterAngle": 18000},
            "/video/supportedShutters": {"shutterAngles": [4500, 9000, 11250, 13500, 15000,
                                                           17280, 18000, 27000, 36000],
                                         "shutterSpeeds": [24, 25, 30, 48, 50, 60, 100, 120,
                                                           200, 250, 500, 1000]},
            "/video/autoExposure": {"mode": "Off", "type": "Iris"},
            "/transports/0/record": {"recording": False},
            "/camera/tallyStatus": {"status": "None"},
            "/camera/power": {"source": "Battery", "milliVolt": 7600,
                              "batteries": [{"milliVolt": 7600, "chargeRemainingPercent": 72}]},
            "/colorCorrection/lift": {"red": 0, "green": 0, "blue": 0, "luma": 0},
            "/colorCorrection/gamma": {"red": 0, "green": 0, "blue": 0, "luma": 0},
            "/colorCorrection/gain": {"red": 1, "green": 1, "blue": 1, "luma": 1},
            "/colorCorrection/offset": {"red": 0, "green": 0, "blue": 0, "luma": 0},
            "/colorCorrection/contrast": {"pivot": 0.5, "adjust": 1},
            "/colorCorrection/color": {"hue": 0, "saturation": 1},
            "/colorCorrection/lumaContribution": {"lumaContribution": 1},
            "/presets": {"presets": ["Studio A.cset", "Exterior.cset"]},
            "/presets/active": {"preset": ""},
        }

    def _iris(self, n=None, stop=None):
        span = math.log(self.F_MAX / self.F_MIN)
        if stop is not None:
            n = math.log(max(self.F_MIN, min(self.F_MAX, stop)) / self.F_MIN) / span
        n = max(0.0, min(1.0, n))
        f = self.F_MIN * math.exp(n * span)
        shown = 1 - n if os.environ.get("MOCK_NORM_INVERT") else n
        return {"apertureStop": round(f, 1), "normalised": round(shown, 4),
                "apertureNumber": round(2 * math.log2(f) * 1000)}

    async def start(self):
        await self.hub.set_connected(True, "MOCK camera (no hardware)")
        for k in WATCHED:
            if k in self.s:
                await self.hub.update(k, self.s[k])

    async def stop(self):
        pass

    async def after_write(self, path):
        pass  # mock broadcasts directly

    async def _set(self, path, value):
        self.s[path] = value
        await self.hub.update(path, value)

    async def _auto_exposure(self, body):
        mode = body.get("mode", self.s["/video/autoExposure"]["mode"])
        typ = body.get("type", self.s["/video/autoExposure"]["type"]) or "Iris"
        if mode not in ("Off", "Continuous", "OneShot"):
            return 400, {"error": "bad mode"}
        parts = [t.strip() for t in typ.split(",") if t.strip()]
        if not parts or any(t not in ("Iris", "Shutter") for t in parts):
            return 400, {"error": f"bad type {typ!r} (mock accepts Iris, Shutter, Iris,Shutter, Shutter,Iris)"}
        cont = mode == "Continuous"
        iris = (self._iris(n=0.42) if "Iris" in parts and mode != "Off"
                else self._iris(stop=self.s["/lens/iris"]["apertureStop"]))
        iris["continuousApertureAutoExposure"] = cont and "Iris" in parts
        await self._set("/lens/iris", iris)
        sh = {k: v for k, v in self.s["/video/shutter"].items() if k != "continuousShutterAutoExposure"}
        sh["continuousShutterAutoExposure"] = cont and "Shutter" in parts
        await self._set("/video/shutter", sh)
        # a one-shot adjusts once and drops back to Off
        await self._set("/video/autoExposure", {"mode": "Off" if mode == "OneShot" else mode, "type": typ})
        return 204, None

    async def request(self, method, path, body=None):
        body = body or {}
        if method == "GET":
            return (200, self.s[path]) if path in self.s else (404, {"error": "not found (mock)"})
        if method == "PUT":
            if path == "/video/whiteBalance/doAuto":
                await self._set("/video/whiteBalance", {"whiteBalance": 5600})
                await self._set("/video/whiteBalanceTint", {"whiteBalanceTint": 0})
                return 204, None
            if path == "/lens/focus/doAutoFocus":
                await self._set("/lens/focus", {"normalised": 0.62})
                return 204, None
            if path == "/transports/0/record":
                await self._set(path, {"recording": bool(body.get("recording"))})
                return 204, None
            if path not in self.s:
                return 404, {"error": "not found (mock)"}
            if path == "/video/autoExposure":
                return await self._auto_exposure(body)
            if path == "/lens/iris" and self.s[path].get("continuousApertureAutoExposure"):
                return 403, {"error": "iris is controlled by auto exposure"}
            if path == "/video/shutter" and self.s[path].get("continuousShutterAutoExposure"):
                return 403, {"error": "shutter is controlled by auto exposure"}
            if (path == "/colorCorrection/gain" and os.environ.get("MOCK_AE_AFTER_CC")
                    and self.s["/lens/iris"].get("continuousApertureAutoExposure")):
                # simulate a camera whose auto exposure cancels picture trims
                old, new = self.s[path].get("luma", 1) or 1, float(body.get("luma", 1)) or 1
                stops = math.log2(new / old) / 0.45
                f = self.s["/lens/iris"]["apertureStop"] * 2 ** (stops / 2)
                iris = self._iris(stop=f)
                iris["continuousApertureAutoExposure"] = True
                await self._set("/lens/iris", iris)
            if path == "/lens/iris":
                if "adjustmentStep" in body:
                    steps = int(body["adjustmentStep"]) * int(os.environ.get("MOCK_IRIS_SIGN", "1"))
                    value = self._iris(stop=self.s[path]["apertureStop"] * 2 ** (steps / 6))
                elif "normalised" in body:
                    n = float(body["normalised"])
                    value = self._iris(n=1 - n if os.environ.get("MOCK_NORM_INVERT") else n)
                elif "apertureStop" in body:
                    value = self._iris(stop=float(body["apertureStop"]))
                else:
                    return 400, {"error": "need normalised or apertureStop"}
            elif path == "/video/shutter":
                value = dict(body)          # angle and speed are exclusive
            else:
                value = {**self.s[path], **body}
            await self._set(path, value)
            return 204, None
        if method == "POST":
            if path == "/transports/0/record":
                await self._set(path, {"recording": True})
                return 204, None
            if path == "/transports/0/stop":
                await self._set("/transports/0/record", {"recording": False})
                return 204, None
        return 405, {"error": f"{method} {path} not supported by mock"}


# ---------------------------------------------------------------- camera discovery

# Default network names Blackmagic cameras use (mDNS .local). Renamed cameras are still found by the subnet scan.
KNOWN_HOSTNAMES = [
    "Pocket-Cinema-Camera-4K", "Pocket-Cinema-Camera-6K", "Pocket-Cinema-Camera-6K-G2",
    "Pocket-Cinema-Camera-6K-Pro", "Blackmagic-Cinema-Camera-6K", "URSA-Broadcast-G2",
    "Micro-Studio-Camera-4K-G2", "Studio-Camera-4K-Plus", "Studio-Camera-4K-Pro",
    "Studio-Camera-4K-Plus-G2", "Studio-Camera-4K-Pro-G2", "Studio-Camera-6K-Pro",
]
MAX_HOSTS_PER_NETWORK = 1024


def local_networks():
    """IPv4 networks this machine is on, as (ipaddress.IPv4Network, own_ip, adapter_name)."""
    import ipaddress
    nets = []
    try:
        import ifaddr
        for ad in ifaddr.get_adapters():
            for ip in ad.ips:
                if isinstance(ip.ip, str):                 # IPv4 only
                    nets.append((ip.ip, ip.network_prefix, ad.nice_name))
    except Exception:                                      # ifaddr missing: fall back to the default route's /24
        import socket
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                nets.append((s.getsockname()[0], 24, "default"))
        except OSError:
            pass
    out, seen = [], set()
    for addr, prefix, name in nets:
        ip = ipaddress.ip_address(addr)
        if ip.is_loopback or ip.is_link_local:             # 169.254/16 is too big to scan; hostnames cover it
            continue
        net = ipaddress.ip_network(f"{addr}/{prefix}", strict=False)
        if net.num_addresses > MAX_HOSTS_PER_NETWORK:      # huge subnet: scan the /24 around us
            net = ipaddress.ip_network(f"{addr}/24", strict=False)
        if net not in seen:
            seen.add(net)
            out.append((net, addr, name))
    return out


async def discover(port=80, networks=None, hostnames=KNOWN_HOSTNAMES, timeout=1.2, concurrency=128):
    """Find Blackmagic cameras by asking every address for /control/api/v1/system/product."""
    import ipaddress
    import socket
    import time
    t0 = time.monotonic()
    if networks is None:
        nets = local_networks()
    else:
        nets = [(ipaddress.ip_network(n, strict=False), None, n) for n in networks]
    own = {a for _, a, _ in nets if a}
    targets = {}                                           # host -> how we found it
    for net, _, _ in nets:
        for h in net.hosts():
            if str(h) not in own:
                targets[str(h)] = "scan"
    found, needs_login = {}, {}
    loop = asyncio.get_running_loop()

    async def resolve(name):
        try:
            infos = await asyncio.wait_for(
                loop.getaddrinfo(name + ".local", port, family=socket.AF_INET, type=socket.SOCK_STREAM), 3)
            return name, infos[0][4][0]
        except Exception:
            return name, None

    resolved = dict(await asyncio.gather(*(resolve(n) for n in hostnames)))
    ip_to_name = {ip: n + ".local" for n, ip in resolved.items() if ip}
    for ip in ip_to_name:
        targets[ip] = "name"

    sem = asyncio.Semaphore(concurrency)
    tmo = ClientTimeout(total=timeout, connect=min(0.8, timeout))
    async with ClientSession(connector=TCPConnector(ssl=False, limit=concurrency, force_close=True)) as session:
        async def probe(ip):
            url = f"http://{ip}:{port}{API}/system/product" if port != 80 else f"http://{ip}{API}/system/product"
            async with sem:
                try:
                    async with session.get(url, timeout=tmo, allow_redirects=False) as r:
                        if r.status == 200:
                            data = await r.json(content_type=None)
                            if isinstance(data, dict) and (data.get("productName") or data.get("deviceName")):
                                found[ip] = data
                        elif r.status == 401:
                            needs_login[ip] = True
                except Exception:
                    pass

        await asyncio.gather(*(probe(ip) for ip in targets))

    def entry(ip, data, login=False):
        host = ip_to_name.get(ip)
        if not host and data.get("deviceName"):
            host = data["deviceName"] + ".local"
        return {"ip": ip, "hostname": host, "productName": data.get("productName"),
                "deviceName": data.get("deviceName"), "softwareVersion": data.get("softwareVersion"),
                "needsLogin": login, "address": ip if port == 80 else f"{ip}:{port}"}

    cameras = [entry(ip, d) for ip, d in found.items()]
    # A 401 on the camera API path from a hostname we looked up is almost certainly a camera with login enabled.
    cameras += [entry(ip, {"productName": "Blackmagic camera (login required)",
                           "deviceName": ip_to_name[ip].removesuffix(".local")}, True)
                for ip in needs_login if ip in ip_to_name and ip not in found]
    others = sorted(ip for ip in needs_login if ip not in ip_to_name)
    cameras.sort(key=lambda c: tuple(int(x) for x in c["ip"].split(".")))
    return {"cameras": cameras, "loginDevices": others,
            "networks": [{"network": str(n), "adapter": a} for n, _, a in nets],
            "addressesScanned": len(targets), "seconds": round(time.monotonic() - t0, 1)}


# ---------------------------------------------------------------- web server

async def index(request):
    return web.FileResponse(HERE / "static" / "index.html")


async def api_proxy(request):
    """/api/<path> -> camera /control/api/v1/<path>. Always answers {status, data}."""
    cam = request.app["ctx"].cam
    path = "/" + request.match_info["path"]
    body = None
    raw = await request.read()
    if raw:
        try:
            body = json.loads(raw)
        except ValueError:
            return web.json_response({"status": 400, "data": {"error": "body is not valid JSON"}})
    status, data = await cam.request(request.method, path, body)
    if request.method in ("PUT", "POST") and status < 300:
        await cam.after_write(path)
    return web.json_response({"status": status, "data": data})


async def ws_handler(request):
    hub = request.app["hub"]
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    hub.clients.add(ws)
    await ws.send_json({"type": "snapshot", "state": hub.state,
                        "connected": hub.connected, "info": hub.info})
    try:
        async for _ in ws:
            pass
    finally:
        hub.clients.discard(ws)
    return ws


class Context:
    """Mutable app state (aiohttp apps are frozen once started)."""

    def __init__(self, cfg, hub, persist):
        self.cfg, self.hub, self.persist = cfg, hub, persist
        self.cam = NullCamera(hub)
        self.lock = asyncio.Lock()
        self.scan_lock = asyncio.Lock()

    async def apply_camera(self):
        async with self.lock:
            await self.cam.stop()
            c = self.cfg
            if c.get("mock"):
                self.cam = MockCamera(self.hub)
            elif c.get("camera"):
                self.cam = RealCamera(self.hub, c["camera"].strip(), c.get("user") or None,
                                      c.get("password") or None, bool(c.get("https")))
            else:
                self.cam = NullCamera(self.hub)
            self.hub.connected, self.hub.info = False, "connecting..."
            await self.hub.reset()
            await self.cam.start()


async def scan_handler(request):
    ctx = request.app["ctx"]
    if ctx.scan_lock.locked():
        return web.json_response({"error": "a scan is already running"}, status=409)
    async with ctx.scan_lock:
        result = await discover()
    if isinstance(ctx.cam, MockCamera):                    # make demo mode discoverable too
        result["cameras"].insert(0, {"ip": "demo", "hostname": None, "productName":
                                     "Blackmagic Pocket Cinema Camera 4K (MOCK)", "deviceName": "demo",
                                     "softwareVersion": "mock", "needsLogin": False, "address": "demo"})
    log.info("scan: %d camera(s) in %ss across %s", len(result["cameras"]), result["seconds"],
             ", ".join(n["network"] for n in result["networks"]) or "no networks")
    return web.json_response(result)


async def get_config(request):
    c = request.app["ctx"].cfg
    return web.json_response({"camera": c.get("camera", ""), "user": c.get("user", ""),
                              "passwordSet": bool(c.get("password")), "https": bool(c.get("https")),
                              "mock": bool(c.get("mock")), "port": c.get("port")})


async def set_config(request):
    ctx = request.app["ctx"]
    try:
        body = await request.json()
    except ValueError:
        return web.json_response({"ok": False, "error": "bad JSON"}, status=400)
    for key in ("camera", "user", "https", "mock"):
        if key in body:
            ctx.cfg[key] = body[key]
    if body.get("password") is not None:            # empty string clears it, missing keeps it
        ctx.cfg["password"] = body["password"]
    if ctx.persist:
        save_config(ctx.cfg)
    await ctx.apply_camera()
    return web.json_response({"ok": True})


def make_app(cfg, on_status=None, persist=True):
    """cfg: dict like DEFAULT_CONFIG. persist: save changes made in Settings to disk."""
    app = web.Application()
    hub = Hub(on_status)
    ctx = Context(cfg, hub, persist)
    app["hub"], app["ctx"] = hub, ctx

    async def on_start(_):
        await ctx.apply_camera()

    async def on_stop(_):
        await ctx.cam.stop()
        for ws in list(hub.clients):
            await ws.close()

    app.on_startup.append(on_start)
    app.on_cleanup.append(on_stop)
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/ccu/config", get_config)
    app.router.add_post("/ccu/config", set_config)
    app.router.add_post("/ccu/scan", scan_handler)
    app.router.add_route("*", "/api/{path:.*}", api_proxy)
    app.router.add_static("/static", HERE / "static")
    return app


class ServerThread(threading.Thread):
    """Runs the web server on a background thread (used by the tray app)."""

    def __init__(self, cfg, on_status=None):
        super().__init__(daemon=True, name="ccu-server")
        self.cfg, self.on_status = cfg, on_status
        self.ready = threading.Event()
        self.error = None
        self.loop = None

    def run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        runner = web.AppRunner(make_app(self.cfg, self.on_status), access_log=None)
        try:
            self.loop.run_until_complete(runner.setup())
            site = web.TCPSite(runner, self.cfg.get("bind", "0.0.0.0"), int(self.cfg.get("port", 8080)))
            self.loop.run_until_complete(site.start())
        except Exception as e:                         # typically: port already in use
            self.error = e
            self.ready.set()
            self.loop.run_until_complete(runner.cleanup())
            return
        self.ready.set()
        try:
            self.loop.run_forever()
        finally:
            self.loop.run_until_complete(runner.cleanup())
            self.loop.close()

    def stop(self):
        if self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)


def main():
    p = argparse.ArgumentParser(description="Web CCU for Blackmagic cameras (REST API)")
    p.add_argument("--camera", help="camera IP or hostname, e.g. Pocket-Cinema-Camera-4K.local")
    p.add_argument("--mock", action="store_true", help="simulate a camera")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--bind", default="0.0.0.0", help="address to listen on (default all)")
    p.add_argument("--user", help="camera login user, if login is enabled in Camera Setup")
    p.add_argument("--password")
    p.add_argument("--https", action="store_true", help="talk to the camera over HTTPS")
    p.add_argument("--saved", action="store_true",
                   help="use (and save to) the settings file shared with the tray app")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config() if args.saved else dict(DEFAULT_CONFIG)
    for key in ("camera", "user", "password"):
        if getattr(args, key):
            cfg[key] = getattr(args, key)
    cfg["https"] = cfg["https"] or args.https
    cfg["mock"] = cfg["mock"] or args.mock
    cfg["port"], cfg["bind"] = args.port, args.bind
    log.info("CCU on http://%s:%d  ->  %s", args.bind, args.port,
             "MOCK camera" if cfg["mock"] else (cfg["camera"] or "no camera yet (set it in Settings)"))
    web.run_app(make_app(cfg, persist=args.saved), host=args.bind, port=args.port, print=None,
                access_log=log if args.verbose else None)


if __name__ == "__main__":
    main()
