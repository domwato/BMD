#!/usr/bin/env python3
"""
Rebuild BMD-CCU.html (the standalone, no-server CCU) from static/index.html (the server UI).

The two pages share the same UI. Only a few blocks differ:
  - how requests reach the camera (straight from the browser vs. through server.py)
  - the connection / live-update code and the built-in demo camera
  - the camera finder and settings (browser scan + localStorage vs. server endpoints)

Those standalone-only blocks live in BMD-CCU.html itself. This script takes them from the current
BMD-CCU.html and puts them into a fresh copy of static/index.html, so UI changes made in
static/index.html carry over to the standalone page.

    python tools/make_standalone.py
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SERVER_UI = ROOT / "static" / "index.html"
STANDALONE = ROOT / "BMD-CCU.html"

# (start marker in server UI, end marker in server UI, start marker in standalone, end marker in standalone)
JS_BLOCKS = [
    ("/* ---------- API helpers ---------- */", "async function put(path, body) {",
     "/* ---------- Camera connection settings (kept in this browser) ---------- */", "async function put(path, body) {"),
    ("/* ---------- Connection to our server ---------- */", "/* ---------- Advanced tab ---------- */",
     "/* ---------- Connection to the camera: REST + live websocket (polling fallback) ---------- */",
     "/* ---------- Advanced tab ---------- */"),
    ("/* ---------- Camera finder ---------- */", "</script>",
     "/* ---------- Camera finder (runs in the browser) ---------- */", "</script>"),
]

# small one-off swaps in the markup
HTML_SWAPS = [
    ('''<link rel="manifest" href="/static/manifest.webmanifest">
<link rel="apple-touch-icon" href="/static/icon-192.png">
<link rel="icon" href="/static/icon-192.png">
<title>Camera CCU</title>''',
     '''<title>BMD CCU</title>
<!-- Standalone BMD CCU: one file, no server. Open it in a browser on the same network as the camera.
     Talks straight to the camera's Camera Control REST API (Pocket 4K/6K: firmware 8.6+). -->'''),
    ('''    <button class="btn primary" id="scanBtn"><span class="spin"></span><span id="scanTxt">🔍 Find cameras on the network</span></button>''',
     '''    <div class="row">
      <label class="field" style="flex:1;min-width:0"><span>Network to search (first three numbers)</span>
        <input type="text" id="scanNet" placeholder="192.168.1" inputmode="decimal" autocomplete="off"></label>
    </div>
    <button class="btn primary" id="scanBtn"><span class="spin"></span><span id="scanTxt">🔍 Find cameras on the network</span></button>'''),
    ('''    <label class="check"><input type="checkbox" id="setMock"> Demo mode (simulated camera, no hardware)</label>''',
     '''    <label class="check"><input type="checkbox" id="setMock"> Demo mode (simulated camera, no hardware)</label>
    <p class="hint">Settings are remembered in this browser only.</p>'''),
    ('''      <p class="hint">Paths are relative to <code>/control/api/v1</code>. The camera's own docs are at
        <code>http://&lt;camera&gt;/control/documentation.html</code>.</p>''',
     '''      <p class="hint">Paths are relative to <code>/control/api/v1</code>. The camera's own API docs:
        <a id="docLink" href="#" target="_blank" rel="noopener" style="color:var(--accent)">open</a>.</p>'''),
]


def between(text, start, end):
    i = text.index(start)
    j = text.index(end, i)
    return i, j


def main():
    server_ui = SERVER_UI.read_text("utf-8")
    old = STANDALONE.read_text("utf-8")
    out = server_ui
    for a, b in HTML_SWAPS:
        if a not in out:
            sys.exit(f"markup changed, update HTML_SWAPS:\n{a[:120]}")
        out = out.replace(a, b, 1)
    for s_start, s_end, a_start, a_end in JS_BLOCKS:
        i, j = between(old, a_start, a_end)
        block = old[i:j]
        k, m = between(out, s_start, s_end)
        out = out[:k] + block + out[m:]
    for bad in ("/ccu/", "connect();", "fetch('/api"):
        if bad in out:
            sys.exit(f"server-only code left in standalone page: {bad}")
    STANDALONE.write_text(out, "utf-8")
    print(f"wrote {STANDALONE.relative_to(ROOT)} ({len(out):,} bytes)")


if __name__ == "__main__":
    main()
