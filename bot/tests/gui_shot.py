"""Pictures of the window, for looking at its layout without putting it on the screen.

    python gui_shot.py OUTPUT_FOLDER [--exe PATH\\EchoCombatSpectatorBot.exe]

Starts the stand-in game (fake_game.py) in a made-up Echo Combat match and the program's window against it, with
its data in a scratch folder and its window fully see-through (it is drawn, but shows on no screen or stream), and saves main.png (the window while the camera
is being directed) and install.png (the installer page). Nothing of the real PC is changed: the window is only
looked at, no button is pressed.
"""
import ctypes
import os
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = os.path.dirname(HERE)
sys.path.insert(0, BOT)
sys.path.insert(0, HERE)

out = os.path.abspath(sys.argv[1])
exe = sys.argv[sys.argv.index("--exe") + 1] if "--exe" in sys.argv else None
os.makedirs(out, exist_ok=True)
box = tempfile.mkdtemp(prefix="ecsb-gui-")
PORT = 6796
os.environ.update({"ECSB_DATA_DIR": os.path.join(box, "data"), "ECSB_REG_PREFIX": f"Software\\EchoCombatSpectatorBot-Test-{os.getpid()}",
                   "ECSB_INSTALL_DIR": os.path.join(box, "program"), "ECSB_STARTMENU_DIR": os.path.join(box, "sm"),
                   "ECSB_DESKTOP_DIR": os.path.join(box, "desk"), "ECSB_WINDOW_HIDDEN": "1"})
import ecsb_common as C  # noqa: E402
import fake_game  # noqa: E402

ctypes.windll.shcore.SetProcessDpiAwareness(2)
user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
user32.FindWindowW.restype = wintypes.HWND
user32.GetWindowDC.restype = wintypes.HDC
user32.GetWindowDC.argtypes = (wintypes.HWND,)
user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.PrintWindow.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
user32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int)
gdi32.SelectObject.argtypes = (wintypes.HDC, wintypes.HANDLE)
gdi32.SelectObject.restype = wintypes.HANDLE
gdi32.GetDIBits.argtypes = (wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                            ctypes.c_void_p, wintypes.UINT)
gdi32.DeleteObject.argtypes = (wintypes.HANDLE,)
gdi32.DeleteDC.argtypes = (wintypes.HDC,)


def shot(title, path):
    hwnd = user32.FindWindowW(None, title)
    if not hwnd:
        print(f"no window titled {title!r}")
        return False
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    wdc = user32.GetWindowDC(hwnd)
    mdc = gdi32.CreateCompatibleDC(wdc)
    bmp = gdi32.CreateCompatibleBitmap(wdc, w, h)
    old = gdi32.SelectObject(mdc, bmp)
    user32.PrintWindow(hwnd, mdc, 2)   # PW_RENDERFULLCONTENT: what the window drew, however see-through it is shown
    header = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    info = ctypes.create_string_buffer(header + b"\0" * 16)
    pixels = ctypes.create_string_buffer(w * h * 4)
    gdi32.SelectObject(mdc, old)
    gdi32.GetDIBits(mdc, bmp, 0, h, pixels, info, 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mdc)
    user32.ReleaseDC(hwnd, wdc)
    raw = pixels.raw
    rows = bytearray()
    for y in range(h):
        row = raw[y * w * 4:(y + 1) * w * 4]
        rows.append(0)
        rgb = bytearray(w * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows += rgb

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))
    print(f"saved {path} ({w}x{h})")
    return True


def start(*args):
    cmd = [exe, *args] if exe else [sys.executable, os.path.join(BOT, "ecsb_main.py"), *args]
    return subprocess.Popen(cmd, env=os.environ)


def close_window():
    hwnd = user32.FindWindowW(None, C.APP_NAME)
    if hwnd:
        user32.PostMessageW(wintypes.HWND(hwnd), 0x0010, 0, 0)   # WM_CLOSE: as if its X had been clicked


game = fake_game.FakeGame(PORT).start()
game.set(mode="match", phase="play")
C.save_settings({"port": PORT})
try:
    app = start("--portable")
    end = time.time() + 40
    while time.time() < end and (C.read_json(C.status_path(PORT)) or {}).get("state") != "directing":
        time.sleep(0.5)
    time.sleep(3.5)   # (the window reads the status once a second, the log every two)
    shot(C.APP_NAME, os.path.join(out, "main.png"))
    close_window()
    try:
        app.wait(15)
    except subprocess.TimeoutExpired:
        app.kill()
    status = C.read_status(PORT)
    print("after closing the window the engine is", "still running (FAIL)" if status and status.get("alive") else "stopped")
    C.stop_engine(PORT)

    app = start("--install-page")
    time.sleep(6 if exe else 3)
    shot(C.APP_NAME, os.path.join(out, "install.png"))
    close_window()
    try:
        app.wait(15)
    except subprocess.TimeoutExpired:
        app.kill()
finally:
    C.stop_engine(PORT)
    game.stop()
