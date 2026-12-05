# BMD CCU — web control panel for Blackmagic cameras

A small Python web server that talks to the camera's **Camera Control REST API** and serves a CCU-style page
you can open from any laptop, tablet or phone on the network.

## Two ways to run it

| | **BMD-CCU.html** (standalone) | **Server / tray app** (`server.py`, `BMD-CCU.exe`) |
|---|---|---|
| Install | Nothing. Open one file in a browser | Python, or the exe |
| Several tablets/phones at once | Each opens its own copy of the file | Everyone opens one address, and they all stay in sync |
| Finding cameras | Scans the network you type in, plus default camera names | Scans every network adapter automatically |
| Camera login | Works over HTTP. Live updates may fall back to polling | Full support |
| Tray icon, start with Windows | No | Yes |

### Standalone: BMD-CCU.html

1. Copy `BMD-CCU.html` to the computer, tablet or phone (email it, AirDrop it, or put it on a USB stick).
2. Open it in Chrome, Edge or Safari on a device on the same network as the camera.
3. Tap **⚙**, then **Find cameras**, then tap your camera. The page remembers it next time.

Things to know:
- Open the file **locally** (`file://…`) or serve it over plain `http://`. If it's served over `https://` (for example from
  GitHub Pages), the browser blocks plain-HTTP camera access. In that case turn on HTTPS on the camera (*Generate Certificate*
  in Camera Setup) and tick *Use HTTPS*.
- It talks to the camera directly, so the camera has to accept requests from a web page. Other browser-based camera
  controllers rely on this too. If yours refuses, use the server version, which has no such restriction.
- *Demo mode* runs a simulated camera inside the page, so you can try the controls without hardware.
- Developers: the shared UI lives in `static/index.html`. After changing it, run `python tools/make_standalone.py` to
  rebuild `BMD-CCU.html`. The standalone-only parts (direct camera access, demo camera, browser scan) are edited in
  `BMD-CCU.html` itself, and the tool keeps them.

## Camera setup (Pocket 4K / 6K)

1. Update the camera to **firmware 8.6 or later**.
2. Plug a **USB-C to Ethernet adapter** into the camera. Blackmagic recommends the Belkin USB-C to Gigabit adapter.
3. Open **Blackmagic Camera Setup**, then go to the network settings. Enable network access/control and set DHCP or a static IP.
   If you turn on login, pass `--user` and `--password` to the server.
4. Check that the camera answers by visiting `http://<camera-ip>/control/documentation.html` in a browser.

## Windows tray app (BMD-CCU.exe)

### Build the exe

**On a Windows PC:** install Python 3.10+ from python.org (tick "Add to PATH"), then double-click **`build.bat`**.
It creates a private build environment, installs everything and writes **`dist\BMD-CCU.exe`**.
That single file runs on any Windows 10/11 PC with no Python installed. Copy it wherever you like.

**Or let GitHub build it:** push this folder to a GitHub repo. The included workflow
(`.github/workflows/build.yml`) builds and smoke-tests the exe on Windows. Download it from
*Actions → latest run → Artifacts*. Push a tag like `v1.0.0` to attach it to a Release as well.

### Using it

- Run `BMD-CCU.exe`. A camera icon appears in the taskbar tray. The dot on the icon is green when the camera is connected
  and red when it isn't. On first run, the browser opens the Settings dialog so you can enter the camera's IP or hostname.
- **Double-click the tray icon** (or choose *Open CCU*) to open the control page.
- Right-click menu: connection status, *Camera settings…*, *Copy network address* (for a tablet or phone on the same network),
  *Start with Windows*, *Open log file*, *Quit*.
- Windows Firewall will ask the first time. Allow **Private networks** so other devices can reach the CCU.
- Settings and the log are kept in `%APPDATA%\BMD-CCU\` (`config.json`, `ccu.log`). To use a port other than 8080,
  run `BMD-CCU.exe --port 9000` once. The new port is saved.
- Running it a second time just opens the existing CCU page.
- `BMD-CCU.exe --no-tray --mock` runs headless in demo mode, which is useful for testing.

The exe isn't code-signed, so SmartScreen may warn the first time ("More info → Run anyway").
To get rid of the warning, sign the exe with a code-signing certificate.

## Run from source


```bash
pip install -r requirements.txt
python server.py --camera 192.168.1.50          # or Pocket-Cinema-Camera-4K.local
python server.py --mock                         # try it with no camera
python tray.py                                  # tray app from source
```

Then open `http://<this-computer>:8080`. Options: `--port`, `--bind`, `--user`, `--password`, `--https`, `--saved` (share settings with the tray app), `-v`.
You can also change the camera at any time from **⚙ Settings** in the page.

## Finding the camera

Open **⚙ Settings** and tap **🔍 Find cameras on the network**, or choose *Find camera on network…* from the tray menu.
On first run this happens automatically. Tap a camera in the list to connect.

How it searches:
- **Every network the computer is on:** it asks each address, on all network adapters, for the camera API's product info
  (`/control/api/v1/system/product`). Only Blackmagic cameras answer that, so it doesn't mistake other devices for cameras.
  Renamed cameras are found too. A typical /24 network takes about 2 seconds.
- **The cameras' default network names:** it also looks up names like `Pocket-Cinema-Camera-4K.local`. This finds a camera
  plugged straight into the laptop with no router, where both sides pick a 169.254.x.x address that's too large a range to scan.
- **Login prompts:** devices that ask for a login on that path are listed separately, because a camera with login turned on
  answers that way too.

If nothing turns up, check:
- the camera is on and its USB-C Ethernet adapter is plugged in
- network access is enabled in Blackmagic Camera Setup (firmware 8.6+)
- the computer is on the same network as the camera


The page is built for **touch screens first** (tablet or phone), and it works the same with a mouse.

- **CCU tab:**
  - **Iris:** a big vertical fader. Push up to open. The ▲/▼ buttons move one iris step (the lens's own step, normally ⅓ stop). The small △/▽ FINE buttons move a tenth of a step. AUTO and ONE-SHOT sit underneath.
  - **ISO, shutter and Kelvin:** big **− value +** steppers. Hold − or + to repeat. Tap the value to get a full-screen picker
    (native ISOs are marked).
  - **Other controls:** quick native-ISO buttons, WB presets and Auto WB, tint, focus with auto focus, zoom, and ND
    (ND only on cameras that have it).
- **Color tab:** lift, gamma, gain and offset (R/G/B/Y), contrast, hue/saturation and luma mix.
- **Advanced tab:** an API explorer for any endpoint, a live view of every property, and an event log.

**Touch controls**

| Do this | To |
|---|---|
| Drag a bar | Adjust it. Bars move relative to your finger and **never jump** to where you touch |
| Slide your finger away from the bar while dragging | Fine control (about 3× and 10× finer) |
| Double-tap a bar | Reset it to its default |
| Hold − / + | Repeat, speeding up the longer you hold |
| Tap **REC** | Start recording |
| **Hold** REC (0.7 s) | Stop recording. A tap won't stop it by accident |
| Tap 🔒 | Lock the panel against stray touches. **Hold** 🔒 to unlock |
| ⛶ | Full screen |

Other touch details:
- The header turns red when the camera is on air and green on preview.
- The screen stays awake where the browser allows it.
- Pinch-zoom and pull-to-refresh are turned off, so a drag can't move the page by mistake.

**Add it to the home screen** for a full-screen app with no browser bars:
- **iPad/iPhone:** in Safari, tap Share, then Add to Home Screen.
- **Android:** in Chrome, open the ⋮ menu, then Add to Home screen.

Keyboard: `[` / `]` fine iris, `-` / `=` ISO, `A` toggles auto exposure, `Esc` closes a picker.

**Auto exposure** (*Auto exposure options…* under the iris) lets the camera drive iris, shutter, or both.
*AUTO* is continuous. *ONE-SHOT* exposes once and goes back to manual. While auto is on, the iris and/or shutter controls are locked
and show an AUTO badge. The camera has **no auto ISO/gain**, so set ISO yourself (400 or 3200 on a Pocket 4K).

The camera's API has no exposure compensation, so the options sheet adds two of its own:

- **One-shot EV:** after each One-shot, the CCU waits for the iris to settle and then offsets it by this many stops
  (+ is brighter), using the camera's own iris steps (normally ⅓ stop each, so +1 EV = 3 steps). It's reliable, but it isn't continuous.
- **Picture trim (experimental):** brightens or darkens the output using colour-correction luma gain (the same control as
  Color → Gain → Y), so it keeps working while auto is on. It affects HDMI/ProRes, not BRAW. With continuous auto iris on, the CCU
  watches the iris after you move the trim and tells you whether the camera is cancelling it out.

## How it works

```
browser  ──HTTP /api/*──▶  server.py  ──HTTP──▶  camera /control/api/v1/*
browser  ◀──websocket /ws── server.py  ◀──websocket── camera /control/api/v1/event/websocket
```

- `/api/<path>` is a straight proxy to `/control/api/v1/<path>`, so anything in Blackmagic's REST docs works from the
  explorer or from your own scripts. Because the browser only talks to this server, there are no CORS problems.
- The server subscribes to the camera's change events, so other users and the camera's own buttons show up live.
  If the websocket isn't available, it polls instead. The header says which mode it's in.
- Several browsers can connect at once and they stay in sync.

## Files

| File | What it is |
|---|---|
| `server.py` | Web server, camera REST/websocket client, mock camera, settings |
| `static/index.html` | The whole browser UI |
| `tray.py` | Tray app and exe entry point |
| `icon.py` | Draws the icon (`python icon.py` regenerates `assets/icon.ico`) |
| `bmd-ccu.spec`, `version_info.txt` | PyInstaller build definition and Windows file properties |
| `build.bat` | One-click Windows build |
| `BMD-CCU.html` | Standalone single-file CCU (no server) |
| `tools/make_standalone.py` | Rebuilds `BMD-CCU.html` from `static/index.html` |

## Extending it

- Add a property to `WATCHED` in `server.py` to keep it live.
- Add a card to `static/index.html`, then add a `case` for its path in `render()` and call `put(path, body)` from your control.
- The colour-correction slider ranges are in the `CC` table. They're set narrower than the API allows so the sliders are easier to control.
- `MockCamera` in `server.py` is a simple fake camera for working on the UI without hardware.

## Notes

- Iris, focus and zoom only work with electronic lenses that support them.
- On firmware 8.6, recording uses `POST /transports/0/record` and `POST /transports/0/stop`. The UI falls back to the older `PUT` if needed.
- This server has no authentication of its own, so keep it on a trusted production network.
