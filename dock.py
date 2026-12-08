"""Pixel Dock: a macOS-style glass dock for Windows, part of Pixel Notch.

Created by notch.pyw (Notch.__init__) when settings["dock_on"] is true; configured from the
"Dock" tab in settings_ui.py. One transparent window: a glass bar (tint + highlight, optional
live blur of what is behind it) with icons, hover magnification, running dots, name labels,
launch bounce, right-click menu, auto-hide; drop a file/app onto it to pin.

Pinned apps live in settings["dock_apps"]:
  [{"id": "Chrome" | "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App" | "C:\\path\\app.exe", "name": "Google Chrome"}]
"id" is a Start Menu AppID (from Get-StartApps) or a file/folder path. Launch = shell:AppsFolder\\<id>.
"""
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import subprocess
import threading
import time

import psutil
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRegion)
from PySide6.QtWidgets import QMenu, QWidget

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
shell32 = ctypes.windll.shell32
gdi32 = ctypes.windll.gdi32
ole32 = ctypes.windll.ole32
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

DOWNLOADS = os.path.join(os.path.expanduser("~"), "Downloads")
RECYCLE = "::{645FF040-5081-101B-9F08-00AA002F954E}"
FIXED = [{"id": DOWNLOADS, "name": "Downloads"}, {"id": RECYCLE, "name": "Recycle Bin"}]

# preferred default pins, matched by Start Menu name (only the ones installed are used)
DEFAULT_NAMES = ["File Explorer", "Google Chrome", "Spotify", "WhatsApp", "Visual Studio Code", "Claude",
                 "Adobe Premiere Pro", "Adobe After Effects", "Settings"]


# ---------------------------------------------------------------- COM helpers (ctypes vtables)
class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    def __init__(self, s):
        super().__init__()
        ole32.CLSIDFromString(ctypes.c_wchar_p("{" + s + "}"), ctypes.byref(self))


IID_IShellItemImageFactory = GUID("BCC18B79-BA16-442F-80C4-8A59C30C463B")
IID_IPropertyStore = GUID("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wt.DWORD)]


PKEY_AppUserModel_ID = PROPERTYKEY(GUID("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), 5)


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("val", ctypes.c_void_p), ("pad", ctypes.c_void_p)]


def work_area():
    """Real work area in Qt logical pixels (Qt's own value lags when the taskbar is hidden/shown)."""
    from PySide6.QtCore import QRect
    scr = QGuiApplication.primaryScreen()
    rc = wt.RECT()
    if not ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rc), 0):
        return scr.availableGeometry()
    d = scr.devicePixelRatio()
    return QRect(int(rc.left / d), int(rc.top / d), int((rc.right - rc.left) / d), int((rc.bottom - rc.top) / d))


def _vcall(obj, index, restype, *args, argtypes=()):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
    return fn(obj, *args)


def _release(obj):
    if obj:
        _vcall(obj, 2, ctypes.c_ulong)


shell32.SHCreateItemFromParsingName.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(GUID),
                                                 ctypes.POINTER(ctypes.c_void_p)]
shell32.SHGetPropertyStoreForWindow.argtypes = [wt.HWND, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]


class BITMAP(ctypes.Structure):
    _fields_ = [("type", ctypes.c_long), ("w", ctypes.c_long), ("h", ctypes.c_long), ("wb", ctypes.c_long),
                ("planes", ctypes.c_ushort), ("bpp", ctypes.c_ushort), ("bits", ctypes.c_void_p)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("w", ctypes.c_long), ("h", ctypes.c_long), ("planes", wt.WORD),
                ("bpp", wt.WORD), ("comp", wt.DWORD), ("img", wt.DWORD), ("xp", ctypes.c_long),
                ("yp", ctypes.c_long), ("used", wt.DWORD), ("imp", wt.DWORD)]


def _hbitmap_to_qimage(hbmp):
    """32-bit shell bitmap (premultiplied alpha, bottom-up) -> QImage keeping transparency."""
    bm = BITMAP()
    gdi32.GetObjectW(hbmp, ctypes.sizeof(bm), ctypes.byref(bm))
    w, h = bm.w, abs(bm.h)
    bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    dc = user32.GetDC(0)
    got = gdi32.GetDIBits(dc, hbmp, 0, h, buf, ctypes.byref(bih), 0)
    user32.ReleaseDC(0, dc)
    if not got:
        return None
    raw = bytearray(buf.raw)
    alpha = raw[3::4]
    if not any(alpha):                          # no alpha at all: treat as opaque
        raw[3::4] = bytes([255]) * (w * h)
        fmt = QImage.Format_ARGB32
    else:
        # some shell bitmaps are premultiplied, some straight: colour > alpha means straight
        straight = any(max(raw[i], raw[i + 1], raw[i + 2]) > raw[i + 3] for i in range(0, len(raw), 4 * 7))
        fmt = QImage.Format_ARGB32 if straight else QImage.Format_ARGB32_Premultiplied
    img = QImage(bytes(raw), w, h, w * 4, fmt).convertToFormat(QImage.Format_ARGB32_Premultiplied)
    # square tiles (store apps) get rounded corners like the rest of the dock
    if img.pixelColor(1, 1).alpha() > 200 and img.pixelColor(w - 2, h - 2).alpha() > 200:
        out = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(w * 0.04, h * 0.04, w * 0.92, h * 0.92), w * 0.22, h * 0.22)
        p.setClipPath(path)
        p.drawImage(QRectF(w * 0.04, h * 0.04, w * 0.92, h * 0.92), img)
        p.end()
        return out
    return img.copy()


def shell_icon(item_id, size=128):
    """Big icon for a path / folder / Start Menu AppID as QImage (None on failure)."""
    path = item_id if (os.path.exists(item_id) or item_id.startswith("::")) else "shell:AppsFolder\\" + item_id
    obj = ctypes.c_void_p()
    if shell32.SHCreateItemFromParsingName(path, None, ctypes.byref(IID_IShellItemImageFactory),
                                           ctypes.byref(obj)) != 0 or not obj:
        return None
    hbmp = wt.HBITMAP()
    try:
        # GetImage(SIZE, SIIGBF flags, HBITMAP*) ; 0 = SIIGBF_RESIZETOFIT
        hr = _vcall(obj, 3, ctypes.c_long, wt.SIZE(size, size), 0, ctypes.byref(hbmp),
                    argtypes=(wt.SIZE, ctypes.c_int, ctypes.POINTER(wt.HBITMAP)))
        if hr != 0 or not hbmp:
            return None
        return _hbitmap_to_qimage(hbmp)
    except Exception:
        return None
    finally:
        if hbmp:
            gdi32.DeleteObject(hbmp)
        _release(obj)


def window_aumid(hwnd):
    store = ctypes.c_void_p()
    if shell32.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(IID_IPropertyStore), ctypes.byref(store)) != 0:
        return ""
    try:
        pv = PROPVARIANT()
        # IPropertyStore::GetValue(REFPROPERTYKEY, PROPVARIANT*) = vtable 5
        if _vcall(store, 5, ctypes.c_long, ctypes.byref(PKEY_AppUserModel_ID), ctypes.byref(pv),
                  argtypes=(ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))) == 0 \
                and pv.vt == 31 and pv.val:              # VT_LPWSTR
            s = ctypes.wstring_at(pv.val)
            ole32.PropVariantClear(ctypes.byref(pv))
            return s
    except Exception:
        pass
    finally:
        _release(store)
    return ""


def process_info(pid):
    """(exe path lower, packaged AUMID) for a process."""
    exe, aumid = "", ""
    h = kernel32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return exe, aumid
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            exe = buf.value.lower()
        n = ctypes.c_uint32(512)
        abuf = ctypes.create_unicode_buffer(512)
        if kernel32.GetApplicationUserModelId(h, ctypes.byref(n), abuf) == 0:
            aumid = abuf.value
    finally:
        kernel32.CloseHandle(h)
    return exe, aumid


WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)


def app_windows():
    """Visible, real top-level windows -> list of (hwnd, keys set)."""
    out, cache = [], {}

    def cb(h, _):
        if not user32.IsWindowVisible(h) or user32.GetWindow(h, 4):      # skip owned windows
            return True
        ex = user32.GetWindowLongW(h, -20)
        if ex & 0x80 and not ex & 0x40000:                                # tool window, not app window
            return True
        if user32.GetWindowTextLengthW(h) == 0:
            return True
        cloaked = ctypes.c_int(0)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value not in cache:
            cache[pid.value] = process_info(pid.value)
        exe, pk = cache[pid.value]
        keys = {k.lower() for k in (exe, pk, window_aumid(h)) if k}
        if exe.endswith("applicationframehost.exe"):          # UWP host: its AUMID is on the window
            keys.discard(exe)
        out.append((h, keys))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def item_keys(it):
    i = it["id"]
    keys = {i.lower()}
    if it.get("exe"):
        keys.add(it["exe"].lower())
    if i == "Microsoft.Windows.Explorer":
        keys.add(os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "explorer.exe").lower())
    return keys


def focus(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                     # SW_RESTORE
    user32.keybd_event(0x12, 0, 0, 0)                  # alt tap lets SetForegroundWindow work
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)


def launch(item_id):
    try:
        if os.path.exists(item_id) or item_id.startswith("::"):
            os.startfile(item_id if not item_id.startswith("::") else "shell:" + item_id)
        else:
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + item_id], creationflags=NOWIN)
    except Exception:
        pass


def start_apps():
    """[{"name", "id"}] from the Start Menu (Get-StartApps). Slow (~1 s): call from a thread."""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
                             capture_output=True, timeout=30, creationflags=NOWIN).stdout
        data = json.loads(out.decode("utf-8", "ignore") or "[]")
        if isinstance(data, dict):
            data = [data]
        return sorted(({"name": d["Name"], "id": d["AppID"]} for d in data if d.get("AppID")),
                      key=lambda d: d["name"].lower())
    except Exception:
        return []


def default_pins():
    apps = start_apps()
    pins = []
    for want in DEFAULT_NAMES:
        hits = [a for a in apps if a["name"].lower().startswith(want.lower())]
        if hits:
            a = sorted(hits, key=lambda a: a["name"], reverse=True)[0]     # newest version first
            if a["id"] not in {p["id"] for p in pins}:
                pins.append({"id": a["id"], "name": a["name"]})
    return pins


# ---------------------------------------------------------------- the dock
class Dock(QWidget):
    PAD = 10            # bar inner padding
    GAP = 8
    HEAD = 70           # room above the bar for magnified icons + label

    def __init__(self, cfg, theme_fn, on_change=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAcceptDrops(True)
        self.setWindowTitle("Pixel Dock")
        self.cfg, self.theme_fn, self.on_change = cfg, theme_fn, on_change
        self.blur = None              # live blur of what's behind the bar (optional)
        self.radius = 22
        self.icons = {}
        self.scales = []
        self._pending = None
        self.bounce = {}            # index -> start time
        self.running = set()
        self.windows = []
        self.hover_i = -1
        self.mouse_x = None
        self.reveal = 1.0           # 0 hidden .. 1 shown (auto-hide)
        self.suppressed = False     # hidden for fullscreen apps
        self.covered = False        # smart hide: the active window overlaps the dock
        self.press = None
        self.last_in = 0.0
        self.timer = QTimer(self, interval=12)
        self.timer.timeout.connect(self.tick)
        self.scan = QTimer(self, interval=1500)
        self.scan.timeout.connect(self.refresh_running)
        self.blur_timer = QTimer(self, interval=200)
        self.blur_timer.timeout.connect(self.grab_blur)
        self.edge = QTimer(self, interval=120)          # auto-hide: watch the bottom edge
        self.edge.timeout.connect(self.watch_edge)
        if not self.cfg.get("dock_apps"):
            threading.Thread(target=self._first_pins, daemon=True).start()
        self.rebuild()

    # ------------------------------------------------------------ items / geometry
    def _first_pins(self):
        self._pending = default_pins()       # applied on the GUI thread by refresh_running

    def items(self):
        its = list(self.cfg.get("dock_apps", [])) + [None] + FIXED       # None = separator
        if len(self.scales) != len(its):
            self.scales = (self.scales + [1.0] * len(its))[:len(its)]
        return its

    def size_(self):
        return int(self.cfg.get("dock_size", 52))

    def mag(self):
        return float(self.cfg.get("dock_mag", 1.7)) if self.cfg.get("dock_magnify", True) else 1.0

    def icon(self, it):
        k = it["id"]
        if k not in self.icons:
            img = shell_icon(k, 256)
            self.icons[k] = QPixmap.fromImage(img) if img is not None else None
        return self.icons[k]

    def rebuild(self):
        its = self.items()
        self.scales = [1.0] * len(its)
        s = self.size_()
        g = work_area()
        n = len(its)
        maxw = int(n * (s + self.GAP) + 2 * self.PAD + s * (self.mag() - 1) * 3 + 40)
        self.win_w = min(g.width(), maxw)
        self.bar_h = s + 2 * self.PAD
        self.win_h = self.bar_h + int(s * (self.mag() - 1)) + self.HEAD
        self.base_bottom = g.bottom() - 6
        self.move_to()
        self.refresh_tint()
        if self.cfg.get("dock_on", True):
            self.scan.start()
            self.edge.start()
            self.refresh_running()
        self.update()

    def refresh_tint(self):
        self.tint = QColor(self.theme_fn().get("tint", "#101014"))
        # live blur needs the dock excluded from screen capture (it would blur itself otherwise)
        live = bool(self.cfg.get("dock_blur", False))
        user32.SetWindowDisplayAffinity(int(self.winId()), 0x11 if live else 0)
        if live:
            self.blur_timer.start()
        else:
            self.blur_timer.stop()
            self.blur = None

    def move_to(self):
        g = work_area()
        y = self.base_bottom - self.win_h + int((1 - self.reveal) * 24) + 1
        geo = (g.x() + (g.width() - self.win_w) // 2, y, self.win_w, self.win_h)
        if geo != getattr(self, "_geo", None):             # moving a window every frame is costly
            self._geo = geo
            self.setGeometry(*geo)
        visible = self.cfg.get("dock_on", True) and not self.suppressed and self.reveal > 0.03
        op = round(min(1.0, self.reveal * 1.15), 3)
        if op != getattr(self, "_op", None):
            self._op = op
            self.setWindowOpacity(op)
        if visible and not self.isVisible():
            self.show()
        elif not visible and self.isVisible():
            self.hide()

    def layout_(self):
        """Per item: (x centre, size) in window coords; separator gets a thin slot."""
        s = self.size_()
        its = self.items()
        widths = [(6 if it is None else s * self.scales[i]) + self.GAP for i, it in enumerate(its)]
        total = sum(widths) - self.GAP
        x = (self.win_w - total) / 2
        out = []
        for i, w in enumerate(widths):
            out.append((x + (w - self.GAP) / 2, w - self.GAP))
            x += w
        return out, total

    def bar_width(self):
        return self.layout_()[1] + 2 * self.PAD

    def base_centres(self):
        s = self.size_()
        its = self.items()
        widths = [(6 if it is None else s) + self.GAP for it in its]
        total = sum(widths) - self.GAP
        x = (self.win_w - total) / 2
        out = []
        for w in widths:
            out.append(x + (w - self.GAP) / 2)
            x += w
        return out

    # ------------------------------------------------------------ animation
    def tick(self):
        s = self.size_()
        cen = self.base_centres()
        its = self.items()
        m = self.mag()
        busy = False
        for i, it in enumerate(its):
            target = 1.0
            if it is not None and self.mouse_x is not None and m > 1:
                d = abs(self.mouse_x - cen[i]) / (s * 2.6)
                if d < 1:
                    target = 1 + (m - 1) * (math.cos(d * math.pi) + 1) / 2
            self.scales[i] += (target - self.scales[i]) * 0.28
            if abs(target - self.scales[i]) > 0.002:
                busy = True
        auto = self.cfg.get("dock_autohide", False) or (self.cfg.get("dock_smart", True) and self.covered)
        want = 1.0 if (not auto or self.mouse_x is not None or self.near_bottom()
                       or time.time() - self.last_in < 0.9) else 0.0
        if abs(want - self.reveal) > 0.01:
            self.reveal += (want - self.reveal) * 0.22
            busy = True
        else:
            self.reveal = want
        if self.bounce:
            busy = True
            now = time.time()
            self.bounce = {k: v for k, v in self.bounce.items() if now - v < 1.6}
        self.move_to()
        self.update()
        if not busy:
            self.timer.stop()

    def near_bottom(self):
        g = QGuiApplication.primaryScreen().geometry()
        p = QCursor.pos()
        cx = g.x() + g.width() / 2
        return p.y() >= g.bottom() - 3 and abs(p.x() - cx) < self.bar_width() / 2 + 20

    def grab_blur(self):
        if not self.isVisible():
            return
        scr = QGuiApplication.primaryScreen()
        g = scr.geometry()
        bw = int(self.bar_width()) + 40
        x = self.x() + (self.win_w - bw) // 2
        y = self.y() + self.win_h - self.bar_h - 20
        pm = scr.grabWindow(0, x - g.x(), y - g.y(), bw, self.bar_h + 20)
        if pm.isNull():
            return
        img = pm.toImage()
        W, H = img.width(), img.height()
        for f in (5, 10):
            img = img.scaled(max(1, W // f), max(1, H // f), Qt.IgnoreAspectRatio,
                             Qt.SmoothTransformation).scaled(W, H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        out = QPixmap.fromImage(img)
        out.setDevicePixelRatio(pm.devicePixelRatio())
        self.blur = (out, x - self.x(), y - self.y())
        self.update()

    def watch_edge(self):
        hiding = self.cfg.get("dock_autohide", False) or self.covered
        if hiding and self.reveal < 1 and self.near_bottom():
            self.kick()
        if self.cfg.get("dock_smart", True):
            cov = self.window_overlaps()
            if cov != self.covered:
                self.covered = cov
                self.kick()

    def window_overlaps(self):
        """Smart hide: is the foreground app window overlapping the dock's bar area?"""
        fg = user32.GetForegroundWindow()
        if not fg or fg == int(self.winId()):
            return self.covered
        b = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(fg, b, 64)
        if b.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "#32768")                 or user32.IsIconic(fg) or not user32.IsWindowVisible(fg):
            return False
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        if pid.value == os.getpid():
            return self.covered
        rc = wt.RECT()
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(fg, 9, ctypes.byref(rc), ctypes.sizeof(rc)) != 0:
            user32.GetWindowRect(fg, ctypes.byref(rc))
        dpr = self.devicePixelRatioF()
        bw = self.bar_width()
        g = work_area()
        left = (g.x() + (g.width() - bw) / 2) * dpr
        top = (self.base_bottom - self.bar_h) * dpr
        return rc.bottom > top and rc.top < top + self.bar_h * dpr and rc.right > left and rc.left < left + bw * dpr

    def kick(self):
        if not self.timer.isActive():
            self.timer.start()

    def refresh_running(self):
        if getattr(self, "_pending", None):
            pins, self._pending = self._pending, None
            if not self.cfg.get("dock_apps"):
                self.save_pins(pins)
                return
        from wallpaper import fullscreen_app_active
        sup = fullscreen_app_active()
        if sup != self.suppressed:
            self.suppressed = sup
            self.move_to()
        try:
            self.windows = app_windows()
        except Exception:
            self.windows = []
        allkeys = set()
        for _h, k in self.windows:
            allkeys |= k
        run = set()
        for i, it in enumerate(self.items()):
            if it and item_keys(it) & allkeys:
                run.add(i)
        if run != self.running:
            self.running = run
            self.update()

    # ------------------------------------------------------------ paint
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        lay, total = self.layout_()
        bw = total + 2 * self.PAD
        bx = (self.win_w - bw) / 2
        by = self.win_h - self.bar_h
        bar = QRectF(bx + 0.5, by + 0.5, bw - 1, self.bar_h - 1)
        path = QPainterPath()
        path.addRoundedRect(bar, self.radius, self.radius)
        t = self.theme_fn()
        p.save()
        p.setClipPath(path)
        if self.blur is not None:
            pm, ox, oy = self.blur
            p.drawPixmap(QPointF(ox, oy), pm)
        tint = QColor(self.tint)
        tint.setAlphaF(float(self.cfg.get("dock_glass", 0.45)) if self.blur is None
                       else float(self.cfg.get("dock_glass", 0.45)) * 0.7)
        p.fillPath(path, tint)
        p.restore()
        hl = QLinearGradient(bar.topLeft(), bar.bottomLeft())
        hl.setColorAt(0, QColor(255, 255, 255, 34))
        hl.setColorAt(0.5, QColor(255, 255, 255, 6))
        hl.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillPath(path, hl)
        acc = QColor(t.get("accent", "#ffffff"))
        acc.setAlpha(26)
        p.fillPath(path, acc)
        p.setPen(QPen(QColor(255, 255, 255, 60), 1.2))
        p.drawPath(path)
        # alpha-2 strip so the whole bar (and auto-hide edge) catches the mouse
        p.fillRect(QRectF(bx, by - 6, bw, self.bar_h + 6), QColor(0, 0, 0, 2))
        s = self.size_()
        now = time.time()
        its = self.items()
        self._hits = []
        for i, it in enumerate(its):
            cx, w = lay[i]
            if it is None:
                p.setPen(QPen(QColor(255, 255, 255, 70), 1))
                p.drawLine(QPointF(cx, by + self.PAD + 4), QPointF(cx, by + self.bar_h - self.PAD - 4))
                continue
            size = s * self.scales[i]
            bottom = by + self.bar_h - self.PAD
            lift = 0.0
            if i in self.bounce:
                el = now - self.bounce[i]
                lift = abs(math.sin(el * math.pi * 2.5)) * s * 0.45 * max(0.0, 1 - el / 1.6)
            r = QRectF(cx - size / 2, bottom - size - lift, size, size)
            pm = self.icon(it)
            if pm is not None and not pm.isNull():
                p.drawPixmap(r, pm, QRectF(pm.rect()))
            else:
                p.setPen(Qt.NoPen)
                g = QLinearGradient(r.topLeft(), r.bottomRight())
                g.setColorAt(0, QColor(t.get("accent", "#888")))
                g.setColorAt(1, QColor(t.get("accent2", "#444")))
                p.setBrush(g)
                p.drawRoundedRect(r, size * 0.22, size * 0.22)
                f = QFont("Segoe UI Variable Display")
                f.setPixelSize(int(size * 0.45))
                f.setWeight(QFont.Bold)
                p.setFont(f)
                p.setPen(QColor("#ffffff"))
                p.drawText(r, Qt.AlignCenter, it["name"][:1].upper())
            if i in self.running:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 220))
                p.drawEllipse(QPointF(cx, by + self.bar_h - 4), 2.2, 2.2)
            self._hits.append((i, r.adjusted(-self.GAP / 2, 0, self.GAP / 2, self.PAD)))
        if 0 <= self.hover_i < len(its) and its[self.hover_i] and self.reveal > 0.9:
            cx, w = lay[self.hover_i]
            size = s * self.scales[self.hover_i]
            name = its[self.hover_i]["name"]
            f = QFont("Segoe UI Variable Display")
            f.setPixelSize(13)
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
            tw = p.fontMetrics().horizontalAdvance(name) + 22
            lr = QRectF(cx - tw / 2, by + self.bar_h - self.PAD - size - 40, tw, 26)
            lr.moveLeft(max(2, min(self.win_w - tw - 2, lr.left())))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(20, 20, 24, 225))
            p.drawRoundedRect(lr, 9, 9)
            p.setPen(QPen(QColor(255, 255, 255, 50), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(lr, 9, 9)
            p.setPen(QColor("#ffffff"))
            p.drawText(lr, Qt.AlignCenter, name)

    # ------------------------------------------------------------ input
    def hit(self, pos):
        for i, r in getattr(self, "_hits", []):
            if r.contains(pos):
                return i
        return -1

    def mouseMoveEvent(self, e):
        self.last_in = time.time()
        pos = e.position()
        by = self.win_h - self.bar_h
        if pos.y() >= by - self.size_() * (self.mag() - 1) - 10:
            self.mouse_x = pos.x()
        else:
            self.mouse_x = None
        i = self.hit(pos)
        if i != self.hover_i:
            self.hover_i = i
        self.kick()

    def enterEvent(self, _e):
        self.setMouseTracking(True)
        self.kick()

    def leaveEvent(self, _e):
        self.last_in = time.time()
        self.mouse_x = None
        self.hover_i = -1
        self.kick()

    def mousePressEvent(self, e):
        self.press = self.hit(e.position())

    def mouseReleaseEvent(self, e):
        i = self.hit(e.position())
        if i < 0 or i != self.press:
            return
        it = self.items()[i]
        if e.button() == Qt.RightButton:
            self.context(i, it, e.globalPosition().toPoint())
            return
        if e.button() != Qt.LeftButton or not it:
            return
        wins = [h for h, k in self.windows if item_keys(it) & k]
        if wins:
            fg = user32.GetForegroundWindow()
            if fg in wins and len(wins) == 1:
                user32.ShowWindow(fg, 6)                   # click again on the active app = minimise
            else:
                nxt = wins[(wins.index(fg) + 1) % len(wins)] if fg in wins else wins[0]
                focus(nxt)
        else:
            self.bounce[i] = time.time()
            self.kick()
            launch(it["id"])
            QTimer.singleShot(2500, self.refresh_running)

    def context(self, i, it, gpos):
        m = QMenu(self)
        if it is None:
            return
        m.addAction("Open", lambda: (launch(it["id"]), self.bounce.__setitem__(i, time.time()), self.kick()))
        wins = [h for h, k in self.windows if item_keys(it) & k]
        if wins:
            m.addAction("Close window" + ("s" if len(wins) > 1 else ""),
                        lambda: [user32.PostMessageW(h, 0x0010, 0, 0) for h in wins])
        pins = self.cfg.get("dock_apps", [])
        if i < len(pins):
            m.addSeparator()
            if i > 0:
                m.addAction("Move left", lambda: self.move_pin(i, -1))
            if i < len(pins) - 1:
                m.addAction("Move right", lambda: self.move_pin(i, 1))
            m.addAction("Remove from Dock", lambda: self.remove_pin(i))
        m.addSeparator()
        m.addAction("Dock settings…", lambda: self.on_change and self.on_change("settings"))
        m.exec(gpos)

    def save_pins(self, pins):
        self.cfg["dock_apps"] = pins
        self.cfg.save()
        self.rebuild()

    def move_pin(self, i, d):
        pins = list(self.cfg["dock_apps"])
        pins[i], pins[i + d] = pins[i + d], pins[i]
        self.save_pins(pins)

    def remove_pin(self, i):
        pins = list(self.cfg["dock_apps"])
        pins.pop(i)
        self.save_pins(pins)

    def add_pin(self, item_id, name):
        pins = list(self.cfg.get("dock_apps", []))
        if item_id not in {p["id"] for p in pins}:
            pins.append({"id": item_id, "name": name})
            self.save_pins(pins)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            if url.isLocalFile():
                path = os.path.normpath(url.toLocalFile())
                name = os.path.splitext(os.path.basename(path))[0] or path
                self.add_pin(path, name)

    # ------------------------------------------------------------ lifecycle
    def apply(self):
        """Settings changed."""
        if not self.cfg.get("dock_on", True):
            self.scan.stop()
            self.edge.stop()
            self.timer.stop()
            self.hide()
            return
        self.rebuild()

    def shutdown(self):
        self.scan.stop()
        self.timer.stop()
        self.close()
