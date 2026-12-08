"""Pixel Notch - a Dynamic-Island style notch for Windows (Qt, Mac-style effects).

Collapsed : black notch at top-centre (clock, battery / equalizer when music plays).
Click     : album art, track, progress bar, media controls, date, battery, CPU/RAM.
Scroll    : system volume up/down.
Banners   : phone-style pop for every Windows notification (WhatsApp, Discord, mail...).
Song pop  : small "now playing" pop when the track changes.
Effects   : spring bounce, anti-aliased curves, inverted top "ears", soft shadow,
            content fade/slide, colours tinted from the album art.
Gesture   : drag the notch up to hide it; press the top-centre edge and drag down to bring it back.
Glass     : blurred see-through panel tinted by the chosen theme (60 themes, own pictures).
Dock      : Spotify, YouTube, WhatsApp, Settings.
Right-click menu: Settings, Do not disturb, Quit.
"""
import asyncio
import ctypes
import datetime as dt
import io
import math
import os
import sys
import threading
import time
import webbrowser
import winreg
from collections import deque

import psutil
from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QAction, QColor, QCursor, QFont, QGuiApplication, QImage, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QWidget

import art
import config
import video
from settings_ui import SettingsWindow, cover, grab_blur, paint_glass
import themes
import wallpaper
import dock
import player as vplayer
import taskbar
from library import LibraryWindow

IPC_NAME = "PixelNotch_ipc"

try:
    from winsdk.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
    )
    from winsdk.windows.storage.streams import Buffer, DataReader, InputStreamOptions
    from winsdk.windows.ui.notifications.management import UserNotificationListener
    from winsdk.windows.ui.notifications import NotificationKinds, KnownNotificationBindings
    from winsdk.windows.foundation import Size
    HAVE_WINRT = True
except Exception:  # winsdk missing -> clock-only notch
    HAVE_WINRT = False

APP_NAME = "PixelNotch"

# ---------- look ----------
FG = QColor("#ffffff")
DIM = QColor("#8e8e93")
SOFT = QColor("#d1d1d6")
TRACK = QColor("#3a3a3c")
ACCENT = QColor("#30d158")
FONT = "Segoe UI Variable Display"
APP_COLORS = {"whatsapp": "#25d366", "discord": "#5865f2", "telegram": "#2aabee",
              "instagram": "#e1306c", "outlook": "#0a64d6", "mail": "#0a64d6",
              "teams": "#6264a7", "gmail": "#ea4335", "chrome": "#fbbc04", "battery": "#30d158"}

SIZES = {"small": (200, 34), "big": (560, 222), "note": (440, 84), "track": (330, 56),
         "video": (600, 338), "vmini": (340, 56)}
RADII = {"small": 16, "big": 34, "note": 30, "track": 22, "video": 30, "vmini": 22}
EAR = 10          # inverted top corner radius (Mac notch look)
PAD = 30          # room for the shadow
WIN_W = max(w for w, _ in SIZES.values()) + 2 * (EAR + PAD)
WIN_H = max(h for _, h in SIZES.values()) + PAD


def single_instance():
    ctypes.windll.kernel32.CreateMutexW(None, False, "PixelNotch_single_instance")
    return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


async def read_stream(ref):
    """Read a WinRT RandomAccessStreamReference into bytes."""
    if ref is None:
        return None
    try:
        stream = await ref.open_read_async()
        size = stream.size
        buf = Buffer(size)
        await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
        data = bytearray(buf.length)
        DataReader.from_buffer(buf).read_bytes(data)
        return bytes(data)
    except Exception:
        return None


def art_color(data):
    """Vivid dominant colour of the album art (for equalizer / progress tint)."""
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB").resize((24, 24))
        best, score = None, -1
        for r, g, b in im.get_flattened_data():
            mx, mn = max(r, g, b), min(r, g, b)
            s = (mx - mn) * (mx / 255)
            if s > score:
                best, score = (r, g, b), s
        c = QColor(*best)
        h, s, v, _ = c.getHsv()
        if s < 60:
            return QColor(ACCENT)
        return QColor.fromHsv(h, max(s, 150), max(v, 210))
    except Exception:
        return QColor(ACCENT)


# ---------- background WinRT worker (media + notifications) ----------
class Worker:
    def __init__(self):
        self.media = {"title": "", "artist": "", "playing": False, "art": None,
                      "pos": 0.0, "dur": 0.0, "pos_at": time.time()}
        self.track_changed = 0.0
        self.notes = deque()
        self._last_key = None
        self._seen = None
        self.loop = asyncio.new_event_loop()
        if HAVE_WINRT:
            threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.create_task(self._poll_media())
        self.loop.create_task(self._poll_notes())
        self.loop.run_forever()

    async def _session(self):
        if getattr(self, "_mgr", None) is None:
            self._mgr = await MediaManager.request_async()
        return self._mgr.get_current_session()

    async def _poll_media(self):
        m = self.media
        while True:
            try:
                s = await self._session()
                if s is None:
                    m.update(title="", artist="", playing=False, art=None, dur=0.0)
                    self._last_key = None
                else:
                    props = await s.try_get_media_properties_async()
                    info = s.get_playback_info()
                    tl = s.get_timeline_properties()
                    playing = int(info.playback_status) == 4
                    key = (props.title, props.artist)
                    m["title"] = props.title or ""
                    m["artist"] = props.artist or ""
                    m["playing"] = playing
                    dur = (tl.end_time - tl.start_time).total_seconds()
                    pos = tl.position.total_seconds()
                    if playing and tl.last_updated_time:
                        age = (dt.datetime.now(dt.timezone.utc) - tl.last_updated_time).total_seconds()
                        if 0 < age < 6 * 3600:
                            pos += age
                    m["dur"] = max(0.0, dur)
                    m["pos"] = min(pos, m["dur"]) if m["dur"] else 0.0
                    m["pos_at"] = time.time()
                    if key != self._last_key:
                        first = self._last_key is None
                        self._last_key = key
                        m["art"] = await read_stream(props.thumbnail)
                        self._art_tries = 0
                        if not first and props.title:
                            self.track_changed = time.time()
                    elif m["art"] is None and getattr(self, "_art_tries", 0) < 20:
                        self._art_tries = getattr(self, "_art_tries", 0) + 1   # Spotify sends the cover late
                        m["art"] = await read_stream(props.thumbnail)
            except Exception:
                pass
            await asyncio.sleep(1)

    async def _poll_notes(self):
        try:
            lst = UserNotificationListener.current
            if int(await lst.request_access_async()) != 1:
                return
        except Exception:
            return
        while True:
            try:
                ns = await lst.get_notifications_async(NotificationKinds.TOAST)
                ids, fresh = set(), []
                for n in ns:
                    ids.add(n.id)
                    if self._seen is not None and n.id not in self._seen:
                        fresh.append(n)
                for n in fresh:
                    await self._push(n)
                self._seen = ids if self._seen is None else (self._seen | ids)
            except Exception:
                pass
            await asyncio.sleep(1)

    async def _push(self, n):
        try:
            app = n.app_info.display_info.display_name
        except Exception:
            app = "Notification"
        texts = []
        try:
            b = n.notification.visual.get_binding(KnownNotificationBindings.toast_generic)
            if b:
                texts = [t.text for t in b.get_text_elements()]
        except Exception:
            pass
        icon = None
        try:
            icon = await read_stream(n.app_info.display_info.get_logo(Size(64, 64)))
        except Exception:
            pass
        self.notes.append({"app": app, "title": texts[0] if texts else app,
                           "body": " ".join(texts[1:]) if len(texts) > 1 else "",
                           "icon": icon})

    def command(self, name):
        if not HAVE_WINRT:
            return

        async def go():
            s = await self._session()
            if s:
                await getattr(s, name)()

        asyncio.run_coroutine_threadsafe(go(), self.loop)

    def seek(self, sec):
        m = self.media
        m["pos"], m["pos_at"] = sec, time.time()
        if not HAVE_WINRT:
            return

        async def go():
            s = await self._session()
            if s:
                await s.try_change_playback_position_async(int(sec * 10_000_000))

        asyncio.run_coroutine_threadsafe(go(), self.loop)

    def live_pos(self):
        m = self.media
        p = m["pos"] + (time.time() - m["pos_at"] if m["playing"] else 0)
        return min(p, m["dur"]) if m["dur"] else 0.0


# ---------- autostart / system ----------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_cmd():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def autostart_get():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def autostart_set(on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, launch_cmd())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


def volume_key(up):
    vk = 0xAF if up else 0xAE  # VK_VOLUME_UP / VK_VOLUME_DOWN
    ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
    ctypes.windll.user32.keybd_event(vk, 0, 2, 0)


def fmt(sec):
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


class Spring:
    """Damped spring: gives the Mac 'bounce' when the notch grows/shrinks."""

    def __init__(self, v):
        self.x, self.v, self.target = float(v), 0.0, float(v)

    def step(self, dt, k, zeta):
        c = 2 * math.sqrt(k) * zeta
        a = k * (self.target - self.x) - c * self.v
        self.v += a * dt
        self.x += self.v * dt

    def settled(self):
        return abs(self.target - self.x) < 0.5 and abs(self.v) < 5


# ---------- window ----------
class Notch(QWidget):
    TRACK_SECS = 3.5
    GLASS_MODES = ("big", "note")

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.NoDropShadowWindowHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle(APP_NAME)
        self.setFixedSize(WIN_W, WIN_H)
        scr = QGuiApplication.primaryScreen().geometry()
        self.move(scr.x() + (scr.width() - WIN_W) // 2, scr.y())

        self.cfg = config.Settings()
        self.work = Worker()
        w, h = SIZES["small"]
        self.sw, self.sh, self.sr = Spring(w), Spring(h), Spring(RADII["small"])
        self.mode = "small"
        self.content_mode = "small"
        self.alpha = 1.0            # content opacity (fade between modes)
        self.shadow = 0.0
        self.glass_t = 0.0          # 0 = solid black notch, 1 = glass panel
        self.blur = None
        self.hover = False
        self.hover_since = 0.0
        self.opened = False
        self.left_since = None
        self.note = None
        self.note_until = 0.0
        self.seen_track = 0.0
        self.track_until = 0.0
        self.buttons = {}
        self._btn = {}
        self.pix_cache = {}
        self.art_cache = (None, None)
        self.vid = {}
        self.tint = QColor(ACCENT)
        self.tint_key = None
        self.sys_text, self.sys_at = "", 0.0
        self.phase = 0.0
        self.dnd = False
        self.hidden = False
        self.off = Spring(0)          # vertical slide (hide/show)
        self.drag_y = None
        self.drag_dy = 0.0
        self.settings_win = None
        self.library_win = None
        self.last = time.perf_counter()
        self.painted_at = 0.0
        self.paint_key = None
        self.dirty_prev = None
        self.fs_hide = False
        self.fs_checked = 0.0
        self.power = None
        self.power_checked = 0.0
        self._mt = {}

        self.menu = QMenu()
        self.menu.addAction("Settings…", self.open_settings)
        self.menu.addAction("Wallpaper Library…", self.open_library)
        self.menu.addAction("Live Lyrics wallpaper (Spotify / YouTube)", self.live_lyrics)
        self.menu.addAction("Lyrics settings…", lambda: self.open_settings(tab=5))
        self.menu.addAction("Dock settings…", lambda: self.open_settings(tab=2))
        self.menu.addAction("Taskbar settings…", lambda: self.open_settings(tab=3))
        self.menu.addSeparator()
        self.menu.addAction("Play a video…", self.choose_video)
        self.menu.addAction("New theme from a video…", self.choose_theme_video)
        self.menu.addSeparator()
        self.menu.addAction("Wallpaper off", lambda: (self.cfg.__setitem__("wallpaper", ""), self.cfg.save(),
                                                       self.wall.apply()))
        self.a_dnd = QAction("Do not disturb", self, checkable=True)
        self.a_dnd.toggled.connect(lambda v: setattr(self, "dnd", v))
        self.menu.addAction(self.a_dnd)
        self.menu.addSeparator()
        self.menu.addAction("Quit Pixel Notch", QApplication.quit)

        self.timer = QTimer(self, timeout=self.tick)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.start(8)
        self.show()
        QGuiApplication.primaryScreen().geometryChanged.connect(self.recenter)
        threading.Thread(target=self._warm_art, daemon=True).start()
        self.wall = wallpaper.WallpaperManager(self.cfg, self.theme)
        self.wall.media_fn = lambda: (dict(self.work.media), self.work.live_pos())
        QTimer.singleShot(1500, self.wall.apply)
        QApplication.instance().aboutToQuit.connect(self.wall.stop)
        self.dock = dock.Dock(self.cfg, self.theme, on_change=lambda what: self.open_settings(tab=2))
        QApplication.instance().aboutToQuit.connect(self.dock.shutdown)
        self.tb = taskbar.Taskbar(self.cfg)
        QApplication.instance().aboutToQuit.connect(self.tb.shutdown)
        # video player (plays inside the notch; pops out to a floating window)
        self.player = vplayer.NotchPlayer(self.cfg["video_volume"])
        self.popout = vplayer.PopOut(self.player)
        self.popout.back.connect(self.unpop)
        self.popout.make_theme.connect(self.theme_from_playing)
        self.popped = False
        self.vbtn = {}
        self.video_grace = False
        self.vsmall = {}
        self.mouse_at, self.mouse_moved = None, 0.0
        self.setAcceptDrops(True)
        start = next((a for a in sys.argv[1:] if vplayer.is_video(a) and os.path.exists(a)), None)
        if start:
            QTimer.singleShot(1200, lambda: self.play_file(start))
        # a second launch (e.g. the "Pixel Wallpaper" shortcut) forwards its request here
        self.ipc = QLocalServer(self)
        QLocalServer.removeServer(IPC_NAME)
        self.ipc.listen(IPC_NAME)
        self.ipc.newConnection.connect(self._ipc)
        if "--library" in sys.argv:
            QTimer.singleShot(1800, self.open_library)

    def _ipc(self):
        sock = self.ipc.nextPendingConnection()
        if sock is None:
            return

        def read():
            msg = bytes(sock.readAll()).decode("utf-8", "ignore").strip()
            if msg == "library":
                self.open_library()
            elif msg == "settings":
                self.open_settings()
            elif msg.startswith("play:"):
                self.play_file(msg[5:])
            sock.disconnectFromServer()
        sock.readyRead.connect(read)

    @staticmethod
    def _warm_art():
        for t in themes.THEMES:
            try:
                if art.has_art(t):
                    art.generate(t)
            except Exception:
                pass

    def recenter(self, *_a):
        scr = QGuiApplication.primaryScreen().geometry()
        self.move(scr.x() + (scr.width() - WIN_W) // 2, scr.y())

    def mtime(self, path):
        """os.path.getmtime with a 2 s cache (paint runs often; disk checks are slow). 0 = missing."""
        now = time.time()
        hit = self._mt.get(path)
        if hit and now - hit[1] < 2.0:
            return hit[0]
        try:
            v = os.path.getmtime(path)
        except OSError:
            v = 0
        self._mt[path] = (v, now)
        return v

    def theme_video(self, tid):
        if not themes.is_custom(tid):
            return 0
        m = self.mtime(video.pack_path(tid))
        return m if m and self.mtime(video.meta_path(tid)) else 0

    # ----- theme -----
    def theme(self):
        return themes.get(self.cfg["theme"])

    def settings_changed(self):
        self.apply_theme()
        self.wall.apply()
        self.tb.apply()
        self.dock.apply()
        QTimer.singleShot(700, self.dock.apply)   # work area settles after the taskbar hides/shows

    def apply_theme(self):
        self.art_cache = (None, None)
        self.update()

    def accent(self):
        if self.cfg["album_colors"] and self.work.media["art"]:
            return self.media_tint()
        if self.theme()["id"] == "default":
            return QColor(ACCENT)
        return QColor(self.theme()["accent"])

    def theme_art(self, w, h):
        """Theme picture, right-aligned, fading out to the left. Cached."""
        t = self.theme()
        user = config.theme_image_path(t["id"])
        dpr = self.devicePixelRatioF()
        W, H = int(w * dpr), int(h * dpr)
        key = (t["id"], self.mtime(user), W, H,
               self.cfg["art_opacity"], self.cfg["art_blend"])
        if self.art_cache[0] == key:
            return self.art_cache[1]
        out = None
        try:
            pic = art.panel_picture(t, W, H, self.cfg["art_opacity"], self.cfg["art_blend"])
            if pic is not None:
                out = QPixmap()
                out.loadFromData(art.to_png(pic))
                out.setDevicePixelRatio(dpr)
        except Exception:
            out = None
        self.art_cache = (key, out)
        return out

    def video_pix(self, w, h):
        """Current frame of the theme's video, colour-matched and faded into the glass."""
        tid = self.theme()["id"]
        mtime = self.theme_video(tid)
        if not mtime:
            self.vid = {}
            return None
        v = self.vid
        dpr = self.devicePixelRatioF()
        W, H = int(w * dpr), int(h * dpr)
        aw = int(W * 0.64)
        if v.get("key") != (tid, mtime):
            lf = video.load_frames(tid)
            if not lf or not lf[1]:
                return None
            v.clear()
            v.update(key=(tid, mtime), fps=lf[0], frames=lf[1], idx=-1, pix=None)
        mkey = (aw, H, self.cfg["art_opacity"])
        if v.get("mkey") != mkey:
            v["mkey"] = mkey
            v["mask"] = QImage.fromData(art.to_png(video.fade_mask(aw, H, self.cfg["art_opacity"])))
            v["idx"] = -1
        idx = int(time.time() * v["fps"]) % len(v["frames"])
        if idx != v["idx"]:
            img = QImage.fromData(v["frames"][idx]).scaled(aw, H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            p = QPainter(img)
            p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            p.drawImage(0, 0, v["mask"])
            p.end()
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(dpr)
            v["pix"], v["idx"] = pix, idx
        return v["pix"]

    # ----- settings / apps -----
    def open_settings(self, tab=None):
        if self.settings_win is None:
            self.settings_win = SettingsWindow(self.cfg, self.settings_changed, autostart_get, autostart_set,
                                               self.wall, self.open_library)
        self.opened = False
        self.settings_win.open()
        if tab is not None:
            self.settings_win.tab_group.button(tab).setChecked(True)
            self.settings_win.show_tab(tab)

    def open_library(self):
        if self.library_win is None:
            self.library_win = LibraryWindow(self.cfg, self.settings_changed, self.wall, self.theme)
        self.opened = False
        self.library_win.open()

    def launch(self, kind):
        self.opened = False
        try:
            if kind == "spotify":
                try:
                    os.startfile("spotify:")
                except OSError:
                    webbrowser.open("https://open.spotify.com")
            elif kind == "youtube":
                webbrowser.open("https://www.youtube.com")
            elif kind == "whatsapp":
                try:
                    os.startfile("whatsapp:")
                except OSError:
                    webbrowser.open("https://web.whatsapp.com")
        except Exception:
            pass

    def live_lyrics(self):
        """One click: synced lyrics of whatever Spotify / YouTube is playing, as the desktop wallpaper."""
        if not str(self.cfg["wallpaper"]).startswith("music:"):
            self.cfg["wallpaper"] = "music:flow"
            self.cfg.save()
        self.wall.restart()                  # always re-attach (desktop layer may have changed)
        if wallpaper.lively_running():
            self.work.notes.append({"app": "Pixel Notch", "title": "Quit Lively Wallpaper",
                                    "body": "Lively covers the Live Lyrics wallpaper", "icon": None})

    # ----- video player -----
    def choose_video(self):
        self.opened = False
        path, _ = QFileDialog.getOpenFileName(None, "Play a video in the notch", os.path.expanduser("~\\Videos"),
                                              "Videos (" + " ".join("*" + e for e in vplayer.VIDEO_EXT) + ")")
        if path:
            self.play_file(os.path.normpath(path))

    def choose_theme_video(self):
        self.open_settings(tab=0)
        self.settings_win.upload_file()

    def theme_from_playing(self):
        if self.player.path:
            path = self.player.path
            self.open_settings(tab=0)
            self.settings_win.new_video_theme(path)

    def play_file(self, path):
        if not os.path.exists(path):
            return
        self.player.open(path)
        if self.popped:
            return
        self.hidden = False
        self.open_panel()
        self.video_grace = True        # stay open until the mouse has visited the panel once

    def pop_out(self):
        self.popped = True
        self.opened = False
        self.player.pinned = False
        self.popout.open()

    def unpop(self):
        self.popped = False
        if self.player.active:
            self.open_panel()

    def close_video(self):
        self.cfg["video_volume"] = round(self.player.volume(), 2)
        self.cfg.save()
        self.player.close()
        self.popped = False
        self.popout.close_pop()
        self.opened = False

    def video_controls(self):
        """Overlay visibility: always while paused, else for 2.5 s after the mouse moves over it."""
        if not self.player.playing:
            return 1.0
        return 1.0 if self.hover and time.time() - self.mouse_moved < 2.5 else 0.0

    def dragEnterEvent(self, e):
        urls = e.mimeData().urls() if e.mimeData().hasUrls() else []
        if any(vplayer.is_video(u.toLocalFile()) for u in urls):
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if vplayer.is_video(u.toLocalFile()):
                self.play_file(os.path.normpath(u.toLocalFile()))
                break

    def small_video_pix(self, w, h):
        """Theme video frame for the closed notch, cropped to fill and darkened."""
        tid = self.theme()["id"]
        mt = self.theme_video(tid)
        if not mt:
            self.vsmall = {}
            return None
        v = self.vsmall
        key = (tid, mt)
        if v.get("key") != key:
            lf = video.load_frames(tid)
            if not lf or not lf[1]:
                return None
            v.clear()
            v.update(key=key, fps=lf[0], frames=lf[1], idx=-1, pix=None)
        dpr = self.devicePixelRatioF()
        W, H = int(w * dpr), int(h * dpr)
        idx = int(time.time() * v["fps"]) % len(v["frames"])
        if v.get("size") != (W, H):
            v.update(size=(W, H), cache={})
        pix = v["cache"].get(idx)
        if pix is None:                      # decode each frame once at notch size, then reuse
            img = QImage.fromData(v["frames"][idx]).scaled(W, H, Qt.KeepAspectRatioByExpanding,
                                                           Qt.FastTransformation)
            img = img.copy((img.width() - W) // 2, (img.height() - H) // 2, W, H)
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(dpr)
            v["cache"][idx] = pix
        v["idx"] = idx
        return pix

    @staticmethod
    def focus_app(name):
        """Clicking a notification brings that app's window to the front."""
        import re
        words = [w for w in re.split(r"\W+", (name or "").lower()) if len(w) > 2 and w not in ("the", "app")]
        if not words or name == "Battery":
            return
        try:
            for h, keys in dock.app_windows():
                if any(w in k for w in words for k in keys):
                    dock.focus(h)
                    return
        except Exception:
            pass

    # ----- geometry -----
    def shape_rect(self):
        w, h = self.sw.x, self.sh.x
        return QRectF((WIN_W - w) / 2, 0, w, h)

    def shape_path(self):
        r = self.shape_rect()
        x0, x1, h = r.left(), r.right(), r.bottom()
        rad = max(2.0, min(self.sr.x, h / 2, r.width() / 2))
        e = EAR
        p = QPainterPath()
        p.moveTo(x0 - e, 0)
        p.quadTo(x0, 0, x0, e)                 # left ear (concave)
        p.lineTo(x0, h - rad)
        p.cubicTo(x0, h - rad * 0.45, x0 + rad * 0.45, h, x0 + rad, h)
        p.lineTo(x1 - rad, h)
        p.cubicTo(x1 - rad * 0.45, h, x1, h - rad * 0.45, x1, h - rad)
        p.lineTo(x1, e)
        p.quadTo(x1, 0, x1 + e, 0)             # right ear
        p.closeSubpath()
        return p

    def inside(self, pos):
        if self.hidden or self.fs_hide:
            return False
        return self.shape_rect().adjusted(-EAR, 0, EAR, 4).translated(0, self.off.x).contains(pos)

    def hidden_strip(self):
        return QRectF((WIN_W - 240) / 2, 0, 240, 8)

    def sample_glass(self):
        """Blur what is behind the notch right now (done just before it expands)."""
        try:
            self.blur = grab_blur(self.x(), self.y(), WIN_W, WIN_H)
        except Exception:
            self.blur = None

    def open_panel(self):
        if not self.opened:
            self.sample_glass()
            self.opened = True
            self.left_since = None

    # ----- state -----
    def update_mode(self):
        now = time.time()
        w = self.work
        hov = self.inside(QPointF(self.mapFromGlobal(QCursor.pos())))
        if hov and not self.hover:
            self.hover_since = now
        self.hover = hov
        # open / close logic
        if self.cfg["open_mode"] == "hover" and hov and not self.opened and not self.hidden \
                and now - self.hover_since > 0.08 and self.drag_y is None:
            self.open_panel()
        if self.opened:
            if hov:
                self.video_grace = False
            if hov or (self.player.active and (self.player.pinned or self.video_grace)):
                self.left_since = None
            elif self.left_since is None:
                self.left_since = now
            elif now - self.left_since > self.cfg["close_delay"]:
                self.opened = False
        # notifications
        if now > self.note_until:
            self.note = None
            if w.notes:
                n = w.notes.popleft()
                if not self.dnd and self.cfg["notifications"]:
                    if not self.opened:
                        self.sample_glass()
                    self.note, self.note_until = n, now + self.cfg["note_secs"]
        if w.track_changed > self.seen_track:
            self.seen_track = w.track_changed
            if self.cfg["song_pop"]:
                self.track_until = now + self.TRACK_SECS
        cur = QCursor.pos()
        if cur != self.mouse_at:
            self.mouse_at, self.mouse_moved = cur, now
        if now - self.fs_checked > 0.5:      # step aside for fullscreen games / videos
            self.fs_checked = now
            fs = wallpaper.fullscreen_app_active() and not self.popout.isFullScreen()
            if fs and not self.fs_hide:
                self.opened = False
            self.fs_hide = fs
        if now - self.power_checked > 2.0:   # charger plugged / unplugged pop
            self.power_checked = now
            b = psutil.sensors_battery()
            if b is not None:
                if self.power is not None and b.power_plugged != self.power and self.cfg["notifications"]:
                    w.notes.append({"app": "Battery", "title": "Charging" if b.power_plugged else "On battery",
                                    "body": f"{int(b.percent)}%", "icon": None})
                self.power = b.power_plugged
        vid = self.player.active and not self.popped
        if self.drag_y is not None:
            mode = self.mode
        elif self.opened:
            mode = "video" if vid else "big"
        elif self.note:
            mode = "note"
        elif vid:
            mode = "vmini"
        elif now < self.track_until and w.media["title"]:
            mode = "track"
        else:
            mode = "small"
        if mode != self.mode:
            self.mode = mode
            self.sr.target = RADII[mode]
        tw, th = SIZES[mode]
        if mode == "small" and hov and not self.hidden:
            tw, th = tw + 16, th + 3           # little grow on hover: "click me"
        self.sw.target, self.sh.target = tw, th

    def tick(self):
        now = time.perf_counter()
        dt_ = min(0.05, now - self.last)
        self.last = now
        self.update_mode()
        growing = self.mode != "small"
        k, z = (260, 0.62) if growing else (300, 0.82)   # bouncy open, calmer close
        steps = max(1, int(dt_ / 0.004))
        for _ in range(steps):
            for s in (self.sw, self.sh, self.sr):
                s.step(dt_ / steps, k, z)
        hide = (self.hidden and not self.note) or self.fs_hide
        base = -(self.sh.x + EAR + 8) if hide else 0.0
        if self.drag_y is not None:
            d = self.drag_dy
            if (d > 0 and not self.hidden) or (d < 0 and self.hidden):
                d *= 0.25                      # rubber band past the limit
            self.off.x = max(-(self.sh.x + EAR + 8), min(40, base + d))
            self.off.v = 0
        else:
            self.off.target = base
            for _ in range(steps):
                self.off.step(dt_ / steps, 320, 0.72)
        # content: fade out old, then fade in new once the shape is ~there
        tw, th = SIZES[self.mode]
        progress = 1 - min(1.0, abs(self.sw.x - tw) / max(1, abs(tw - SIZES["small"][0]) or 1))
        if self.content_mode != self.mode:
            self.alpha -= dt_ * 9
            if self.alpha <= 0:
                self.alpha = 0
                self.content_mode = self.mode
        elif progress > 0.7 or self.mode == "small":
            self.alpha = min(1.0, self.alpha + dt_ * 5)
        gt = 1.0 if self.mode in self.GLASS_MODES else 0.0
        self.glass_t += (gt - self.glass_t) * min(1, dt_ * (7 if gt else 10))
        target_sh = 1.0 if self.mode in self.GLASS_MODES else 0.35 if self.mode == "track" else 0
        self.shadow += (target_sh - self.shadow) * min(1, dt_ * 8)
        self.phase += dt_ * 14
        self.pace(gt, target_sh)

    def pace(self, gt, target_sh):
        """Repaint only when needed. Idle notch = ~0 repaints instead of 125/s."""
        busy = (self.drag_y is not None or not (self.sw.settled() and self.sh.settled() and self.sr.settled())
                or not self.off.settled() or self.content_mode != self.mode or self.alpha < 0.999
                or abs(gt - self.glass_t) > 0.003 or abs(target_sh - self.shadow) > 0.003)
        mode = self.mode
        if busy:
            fps = 1000
        elif mode == "small":
            if self.fs_hide or self.hidden:
                fps = 0
            elif self.work.media["playing"] and self.work.media["title"]:
                fps = 30
            elif self.vsmall.get("frames") and self.cfg["video_small"] and self.cfg["play_video"]:
                fps = self.vsmall["fps"]
            else:
                fps = 0
        elif mode in ("video", "vmini"):
            fps = 30 if self.player.playing or self.hover else 8
        else:   # panel / banners: smooth while the mouse moves, calm otherwise
            fps = 60 if self.hover and time.time() - self.mouse_moved < 0.4 else 24
        want = 8 if (busy or self.hover or mode != "small") else 50
        if self.timer.interval() != want:
            self.timer.setInterval(want)
        key = (self.clock(), self.sysinfo() if mode in ("small", "big") else "", self.hidden, self.fs_hide,
               bool(self.work.media["title"]), self.work.media["playing"])
        now = time.time()
        if busy or key != self.paint_key or (fps and now - self.painted_at >= 1 / fps - 0.003):
            self.paint_key = key
            self.painted_at = now
            r = self.shape_rect().adjusted(-(EAR + PAD), -2, EAR + PAD, PAD).translated(0, self.off.x)
            r = r.united(self.hidden_strip())
            dirty = r if self.dirty_prev is None else r.united(self.dirty_prev)
            self.dirty_prev = r
            self.update(dirty.toAlignedRect())

    # ----- input -----
    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self.menu.popup(e.globalPosition().toPoint())
            return
        if e.button() == Qt.LeftButton:
            self.drag_y = e.globalPosition().y()
            self.drag_dy = 0.0

    def mouseMoveEvent(self, e):
        if self.drag_y is not None:
            self.drag_dy = e.globalPosition().y() - self.drag_y

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self.drag_y is None:
            return
        dy = e.globalPosition().y() - self.drag_y
        self.drag_y, self.drag_dy = None, 0.0
        # notch sits at the screen top, so an upward drag can only travel ~20px
        if not self.hidden and dy < -8:
            self.hidden = True
            self.opened = False
            return
        if self.hidden and dy > 14:
            self.hidden = False
            return
        if abs(dy) < 5 and not self.hidden:
            self.click(e.position())

    def click(self, p):
        p = QPointF(p.x(), p.y() - self.off.x)
        for name, rect in self.buttons.items():
            if rect.contains(p):
                if name.startswith("v_"):
                    self.video_click(name, p, rect)
                elif name == "seek":
                    d = self.work.media["dur"]
                    self.work.seek(max(0.0, min(1.0, (p.x() - rect.left()) / rect.width())) * d)
                elif name == "dismiss":
                    self.note_until = 0
                    if self.note:
                        self.focus_app(self.note["app"])
                elif name == "settings":
                    self.open_settings()
                elif name == "app:video":
                    self.choose_video()
                elif name.startswith("app:"):
                    self.launch(name[4:])
                else:
                    self.work.command(name)
                    if name == "try_toggle_play_pause_async":
                        self.work.media["playing"] = not self.work.media["playing"]
                return
        if not self.opened and self.mode in ("small", "track", "vmini"):
            self.open_panel()
        elif self.opened and self.mode == "video":
            self.player.toggle()           # click the picture = play / pause
        elif self.opened and p.y() < 26:
            self.opened = False            # click the top strip to close

    def video_click(self, name, p, rect):
        if vplayer.act(self.player, name, p, rect):
            return
        if name == "v_close":
            self.close_video()
        elif name == "v_pop":
            self.pop_out()
        elif name == "v_pin":
            self.player.pinned = not self.player.pinned
        elif name == "v_theme":
            self.theme_from_playing()

    def wheelEvent(self, e):
        if self.mode in ("video", "vmini") and self.player.active:
            self.player.set_volume(self.player.volume() + (0.05 if e.angleDelta().y() > 0 else -0.05))
            self.mouse_moved = time.time()
            return
        volume_key(e.angleDelta().y() > 0)

    # ----- helpers -----
    def pix(self, data, size, radius):
        if not data:
            return None
        key = (hash(data), size, radius, self.devicePixelRatioF())
        if key not in self.pix_cache:
            if len(self.pix_cache) > 30:
                self.pix_cache.clear()
            src = QPixmap()
            if not src.loadFromData(data):
                self.pix_cache[key] = None
                return None
            dpr = self.devicePixelRatioF()
            px = int(size * dpr)
            src = src.scaled(px, px, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            out = QPixmap(px, px)
            out.fill(Qt.transparent)
            p = QPainter(out)
            p.setRenderHint(QPainter.Antialiasing)
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 0, px, px), radius * dpr, radius * dpr)
            p.setClipPath(path)
            p.drawPixmap(0, 0, src)
            p.end()
            out.setDevicePixelRatio(dpr)
            self.pix_cache[key] = out
        return self.pix_cache[key]

    def sysinfo(self):
        if time.time() - self.sys_at > 1.5:
            b = psutil.sensors_battery()
            parts = []
            if b:
                parts.append(("⚡" if b.power_plugged else "") + f"{int(b.percent)}%")
            parts.append(f"CPU {int(psutil.cpu_percent())}%")
            parts.append(f"RAM {int(psutil.virtual_memory().percent)}%")
            self.sys_text = "   ".join(parts)
            self.sys_at = time.time()
        return self.sys_text

    def clock(self, now=None):
        if self.cfg["clock24"]:
            return time.strftime("%H:%M", now or time.localtime())
        return time.strftime("%I:%M", now or time.localtime()).lstrip("0")

    def media_tint(self):
        art = self.work.media["art"]
        k = hash(art) if art else None
        if k != self.tint_key:
            self.tint_key = k
            self.tint = art_color(art) if art else QColor(ACCENT)
        return self.tint

    @staticmethod
    def app_color(app):
        a = app.lower()
        for k, v in APP_COLORS.items():
            if k in a:
                return QColor(v)
        return QColor("#0a84ff")

    def text(self, p, x, y, s, size, color, bold=False, align=Qt.AlignLeft, w=None):
        f = QFont(FONT)
        f.setPixelSize(size)
        f.setWeight(QFont.DemiBold if bold else QFont.Normal)
        p.setFont(f)
        p.setPen(color)
        fm = p.fontMetrics()
        if w:
            s = fm.elidedText(s, Qt.ElideRight, int(w))
        tw = fm.horizontalAdvance(s)
        if align == Qt.AlignRight:
            x -= tw
        elif align == Qt.AlignHCenter:
            x -= tw / 2
        p.drawText(QPointF(x, y + fm.ascent() / 2 - 1), s)

    def eq(self, p, x, y, hmax, n=4, color=ACCENT):
        playing = self.work.media["playing"]
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        for i in range(n):
            if playing:
                k = 0.3 + 0.7 * abs(math.sin(self.phase * (0.9 + i * 0.17) + i * 1.3))
            else:
                k = 0.18
            bh = max(3, hmax * k)
            p.drawRoundedRect(QRectF(x + i * 5.5, y - bh / 2, 3, bh), 1.5, 1.5)

    def hovered(self, rect):
        return rect.translated(self.shape_rect().left(), self.off.x).contains(
            QPointF(self.mapFromGlobal(QCursor.pos())))

    def app_icon(self, p, kind, rect):
        c = rect.center()
        r = rect.width() / 2
        hov = self.hovered(rect)
        if hov:
            r *= 1.12                                  # little pop on hover
        p.setPen(Qt.NoPen)
        if kind == "spotify":
            p.setBrush(QColor("#1ed760"))
            p.drawEllipse(c, r, r)
            pen = QPen(QColor("#000000"), r * 0.16, Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            for i, (wf, yf) in enumerate(((1.15, -0.28), (0.95, 0.02), (0.72, 0.30))):
                aw = r * wf
                p.drawArc(QRectF(c.x() - aw / 2 * 1.25, c.y() + yf * r - aw * 0.12, aw * 1.25, aw * 0.9),
                          20 * 16, 140 * 16)
        elif kind == "youtube":
            p.setBrush(QColor("#ff0033"))
            p.drawRoundedRect(QRectF(c.x() - r, c.y() - r * 0.72, 2 * r, 1.44 * r), r * 0.42, r * 0.42)
            tri = QPainterPath()
            tri.moveTo(c.x() - r * 0.3, c.y() - r * 0.36)
            tri.lineTo(c.x() + r * 0.42, c.y())
            tri.lineTo(c.x() - r * 0.3, c.y() + r * 0.36)
            tri.closeSubpath()
            p.fillPath(tri, QColor("#ffffff"))
        elif kind == "whatsapp":
            p.setBrush(QColor("#25d366"))
            p.drawEllipse(c, r, r)
            p.setPen(QPen(QColor("#ffffff"), r * 0.13))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, r * 0.58, r * 0.58)
            tail = QPainterPath()
            tail.moveTo(c.x() - r * 0.45, c.y() + r * 0.35)
            tail.lineTo(c.x() - r * 0.62, c.y() + r * 0.66)
            tail.lineTo(c.x() - r * 0.22, c.y() + r * 0.55)
            p.drawPath(tail)
            f = QFont("Segoe UI Symbol")
            f.setPixelSize(int(r * 0.7))
            p.setFont(f)
            p.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), Qt.AlignCenter, "✆")
        elif kind == "video":
            g = QLinearGradient(c.x() - r, c.y() - r, c.x() + r, c.y() + r)
            g.setColorAt(0, QColor("#a259ff"))
            g.setColorAt(1, QColor("#ff4fa3"))
            p.setBrush(g)
            p.drawRoundedRect(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), r * 0.45, r * 0.45)
            tri = QPainterPath()
            tri.moveTo(c.x() - r * 0.28, c.y() - r * 0.4)
            tri.lineTo(c.x() + r * 0.45, c.y())
            tri.lineTo(c.x() - r * 0.28, c.y() + r * 0.4)
            tri.closeSubpath()
            p.fillPath(tri, QColor("#ffffff"))
        elif kind == "settings":
            p.setBrush(QColor(255, 255, 255, 40 if hov else 22))
            p.drawEllipse(c, r, r)
            f = QFont("Segoe UI Symbol")
            f.setPixelSize(int(r * 1.15))
            p.setFont(f)
            p.setPen(FG)
            p.drawText(QRectF(c.x() - r, c.y() - r - 1, 2 * r, 2 * r), Qt.AlignCenter, "⚙")

    # ----- painting -----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                         | QPainter.SmoothPixmapTransform)
        # near-invisible strip (alpha 2) so the hidden notch can still be grabbed
        if self.hidden or self.off.x < -5:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 2))
            p.drawRect(self.hidden_strip())
            p.setBrush(QColor(255, 255, 255, 70))
            p.drawRoundedRect(QRectF(WIN_W / 2 - 22, 1, 44, 3), 1.5, 1.5)
        p.translate(0, self.off.x)
        path = self.shape_path()
        r = self.shape_rect()
        # soft shadow
        if self.shadow > 0.02:
            p.setBrush(Qt.NoBrush)
            for i in range(12, 0, -1):
                a = int(14 * self.shadow * (1 - i / 13))
                p.setPen(QPen(QColor(0, 0, 0, a), i * 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPath(path.translated(0, 4))
        # glass body, cross-faded with the solid black notch
        if self.glass_t > 0.02:
            t = self.theme()
            glows = t["id"] != "default"
            paint_glass(p, path, r, self.blur, t["tint"], self.cfg["glass"],
                        t["accent"] if glows else None, t["accent2"] if glows else None,
                        blur_at=QPointF(0, -self.off.x))
            if self.content_mode == "big":
                bw, bh = SIZES["big"]
                vp = self.video_pix(bw, bh) if self.cfg["play_video"] else None
                if vp is not None:
                    p.save()
                    p.setClipPath(path)
                    p.setOpacity(self.alpha)
                    p.drawPixmap(QPointF(r.left() + bw - vp.width() / vp.devicePixelRatio(), 0), vp)
                    p.restore()
                art = None if vp is not None else self.theme_art(bw, bh)
                if art is not None:
                    p.save()
                    p.setClipPath(path)
                    p.setOpacity(self.alpha)
                    p.drawPixmap(QPointF(r.left(), 0), art)
                    p.restore()
        if self.glass_t < 0.98:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, int(255 * (1 - self.glass_t))))
            p.drawPath(path)

        self.buttons = {}
        if self.alpha <= 0.01:
            return
        p.setClipPath(path)
        p.setOpacity(self.alpha)
        p.translate(r.left(), (1 - self.alpha) * -6)     # slide-in from above
        self._btn = {}
        getattr(self, "paint_" + self.content_mode)(p, r.width(), r.height())
        self.buttons = {k: v.translated(r.left(), 0) for k, v in self._btn.items()}
        p.end()

    def paint_small(self, p, w, h):
        vp = self.small_video_pix(w, h) if self.cfg["video_small"] and self.cfg["play_video"] else None
        if vp is not None:
            p.drawPixmap(QPointF(0, 0), vp)
            p.fillRect(QRectF(0, 0, w, h), QColor(0, 0, 0, 105))
        self.text(p, 16, h / 2, self.clock(), 13, FG, True)
        if self.work.media["title"]:
            self.eq(p, w - 34, h / 2, 14, color=self.accent())
        else:
            first = self.sysinfo().split("   ")[0]
            if not first.startswith("CPU"):
                self.text(p, w - 15, h / 2, first, 11, DIM, True, Qt.AlignRight)

    def paint_track(self, p, w, h):
        m = self.work.media
        size = 36
        x = 11
        px = self.pix(m["art"], size, 9)
        if px:
            p.drawPixmap(QPointF(x, (h - size) / 2), px)
        tx = x + size + 10
        self.text(p, tx, h / 2 - 9, m["title"], 13, FG, True, w=w - tx - 50)
        self.text(p, tx, h / 2 + 9, m["artist"], 11, DIM, w=w - tx - 50)
        self.eq(p, w - 36, h / 2, 18, color=self.accent())

    def paint_note(self, p, w, h):
        n = self.note or {"app": "", "title": "", "body": "", "icon": None}
        col = self.app_color(n["app"])
        size = 48
        x = 16
        px = self.pix(n["icon"], size, 13)
        if px:
            p.drawPixmap(QPointF(x, (h - size) / 2), px)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(QRectF(x, (h - size) / 2, size, size))
            self.text(p, x + size / 2, h / 2, n["app"][:1].upper(), 20, FG, True, Qt.AlignHCenter)
        tx = x + size + 13
        maxw = w - tx - 22
        self.text(p, tx, h / 2 - 22, n["app"], 11, col, True)
        self.text(p, w - 20, h / 2 - 22, "now", 11, DIM, align=Qt.AlignRight)
        self.text(p, tx, h / 2 - 3, n["title"], 14, FG, True, w=maxw)
        if n["body"]:
            self.text(p, tx, h / 2 + 16, n["body"], 12, SOFT, w=maxw)
        left = max(0.0, (self.note_until - time.time()) / self.cfg["note_secs"])
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 40))
        p.drawRoundedRect(QRectF(tx, h - 8, maxw, 2.5), 1.25, 1.25)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(tx, h - 8, maxw * left, 2.5), 1.25, 1.25)
        self._btn = {"dismiss": QRectF(0, 0, w, h)}

    def paint_video(self, p, w, h):
        loc = QPointF(self.mapFromGlobal(QCursor.pos())) - QPointF(self.shape_rect().left(), self.off.x)
        self._btn = vplayer.paint_video(p, QRectF(0, 0, w, h), self.player, 0, self.devicePixelRatioF(),
                                        self.video_controls(), loc if self.hover else None)

    def paint_vmini(self, p, w, h):
        pl = self.player
        tw, th = 64, 38
        x, y = 10, (h - th) / 2
        vplayer.paint_video(p, QRectF(x, y, tw, th), pl, 9, self.devicePixelRatioF(), 0, fill=True)
        tx = x + tw + 11
        self.text(p, tx, h / 2 - 8, pl.title, 13, FG, True, w=w - tx - 52)
        frac = pl.pos() / pl.dur() if pl.dur() > 0 else 0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 50))
        bw = w - tx - 52
        p.drawRoundedRect(QRectF(tx, h / 2 + 8, bw, 3), 1.5, 1.5)
        p.setBrush(self.accent())
        p.drawRoundedRect(QRectF(tx, h / 2 + 8, max(3, bw * frac), 3), 1.5, 1.5)
        rect = QRectF(w - 42, h / 2 - 15, 30, 30)
        if self.hovered(rect):
            p.setBrush(QColor(255, 255, 255, 34))
            p.drawEllipse(rect)
        f = QFont("Segoe UI Symbol")
        f.setPixelSize(16)
        p.setFont(f)
        p.setPen(FG)
        p.drawText(rect, Qt.AlignCenter, "⏸" if pl.playing else "▶")
        self._btn["v_play"] = rect

    def paint_big(self, p, w, h):
        now = time.localtime()
        m = self.work.media
        pad = 22
        rx = w - pad
        self.text(p, rx, pad + 14, self.clock(now), 32, FG, True, Qt.AlignRight)
        self.text(p, rx, pad + 44, time.strftime("%A, %d %b", now), 12, SOFT, align=Qt.AlignRight)
        self.text(p, rx, pad + 64, self.sysinfo(), 11, DIM, align=Qt.AlignRight)

        lx = pad
        art = 92
        top = pad
        tint = self.accent()
        if not m["title"]:
            self.text(p, lx, top + 30, "Nothing playing", 17, FG, True)
            self.text(p, lx, top + 54, "Tap Spotify or YouTube below to start music", 12, SOFT)
        else:
            px = self.pix(m["art"], art, 16)
            if px:
                for i in range(6, 0, -1):   # soft coloured glow behind the art
                    g = QColor(tint)
                    g.setAlpha(int(12 * (1 - i / 7)))
                    p.setPen(Qt.NoPen)
                    p.setBrush(g)
                    p.drawRoundedRect(QRectF(lx - i * 2, top - i * 2 + 3, art + i * 4, art + i * 4),
                                      16 + i * 2, 16 + i * 2)
                p.drawPixmap(QPointF(lx, top), px)
            else:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 25))
                p.drawRoundedRect(QRectF(lx, top, art, art), 16, 16)
                self.text(p, lx + art / 2, top + art / 2, "♪", 30, SOFT, align=Qt.AlignHCenter)
            tx = lx + art + 16
            barw = w * 0.62 - art
            self.text(p, tx, top + 9, m["title"], 15, FG, True, w=barw)
            self.text(p, tx, top + 29, m["artist"], 12, SOFT, w=barw - 30)
            self.eq(p, tx + barw - 20, top + 29, 12, color=tint)
            by = top + 48
            seek = QRectF(tx, by - 7, barw, 18)
            hot = m["dur"] > 0 and self.hovered(seek)
            bh = 6 if hot else 4
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 45))
            p.drawRoundedRect(QRectF(tx, by + 2 - bh / 2, barw, bh), bh / 2, bh / 2)
            if m["dur"] > 0:
                pos = self.work.live_pos()
                p.setBrush(tint)
                p.drawRoundedRect(QRectF(tx, by + 2 - bh / 2, max(4, barw * pos / m["dur"]), bh), bh / 2, bh / 2)
                if hot:
                    p.setBrush(FG)
                    p.drawEllipse(QPointF(tx + barw * pos / m["dur"], by + 2), 6, 6)
                self._btn["seek"] = seek
                self.text(p, tx, by + 13, fmt(pos), 10, DIM)
                self.text(p, tx + barw, by + 13, "-" + fmt(m["dur"] - pos), 10, DIM,
                          align=Qt.AlignRight)
            cy = top + art - 8
            icons = [("try_skip_previous_async", "⏮"),
                     ("try_toggle_play_pause_async", "⏸" if m["playing"] else "▶"),
                     ("try_skip_next_async", "⏭")]
            mid = tx + barw / 2
            f = QFont("Segoe UI Symbol")
            for i, (cmd, icon) in enumerate(icons):
                bx = mid + (i - 1) * 44
                rect = QRectF(bx - 17, cy - 17, 34, 34)
                if self.hovered(rect):
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(255, 255, 255, 34))
                    p.drawEllipse(rect)
                f.setPixelSize(22 if i == 1 else 18)
                p.setFont(f)
                p.setPen(FG)
                p.drawText(rect, Qt.AlignCenter, icon)
                self._btn[cmd] = rect

        # dock
        if self.cfg["show_dock"]:
            dy = h - 54
            p.setPen(QPen(QColor(255, 255, 255, 28), 1))
            p.drawLine(QPointF(pad, dy), QPointF(w - pad, dy))
            cy = h - 28
            for i, kind in enumerate(("spotify", "youtube", "whatsapp", "video")):
                rect = QRectF(pad + i * 48, cy - 15, 30, 30)
                self.app_icon(p, kind, rect)
                self._btn["app:" + kind] = rect.adjusted(-4, -4, 4, 4)
            self.text(p, pad + 4 * 48 + 2, cy, self.theme()["name"], 11, DIM)
            rect = QRectF(w - pad - 30, cy - 15, 30, 30)
            self.app_icon(p, "settings", rect)
            self._btn["settings"] = rect.adjusted(-4, -4, 4, 4)
        else:
            rect = QRectF(w - pad - 26, h - pad - 26, 26, 26)
            self.app_icon(p, "settings", rect)
            self._btn["settings"] = rect


def forward_to_running(msg):
    """Already running: hand the request (e.g. open the library) to that instance."""
    app = QApplication(sys.argv)
    sock = QLocalSocket()
    sock.connectToServer(IPC_NAME)
    if sock.waitForConnected(1500):
        sock.write(msg.encode("utf-8"))
        sock.flush()
        sock.waitForBytesWritten(1000)
        sock.waitForDisconnected(1000)
    del app


if __name__ == "__main__":
    if not single_instance():
        vid = next((a for a in sys.argv[1:] if vplayer.is_video(a) and os.path.exists(a)), None)
        forward_to_running("play:" + os.path.abspath(vid) if vid else "library" if "--library" in sys.argv
                           else "settings" if "--settings" in sys.argv else "")
    else:
        app = QApplication(sys.argv)
        app.setQuitOnLastWindowClosed(False)
        n = Notch()
        sys.exit(app.exec())
