# PyInstaller build spec for BMD-CCU.exe (one standalone file, no console, tray icon).
# Build with:  build.bat   (or: pyinstaller --noconfirm bmd-ccu.spec)
import sys

a = Analysis(
    ["tray.py"],
    pathex=[],
    datas=[("static", "static"), ("assets/icon.ico", "assets")],
    hiddenimports=[
        # pystray picks its backend at runtime, so PyInstaller can't see it
        "pystray._win32" if sys.platform == "win32" else
        "pystray._darwin" if sys.platform == "darwin" else "pystray._xorg",
    ],
    excludes=["tkinter", "unittest", "pydoc", "test"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="BMD-CCU",
    icon="assets/icon.ico",
    console=False,          # tray app: no black console window
    upx=False,              # UPX-packed exes trigger more antivirus false positives
    strip=False,
    debug=False,
    version="version_info.txt" if sys.platform == "win32" else None,
)
