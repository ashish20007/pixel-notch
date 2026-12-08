"""Pixel Wallpaper: a full wallpaper library window (Lively-style manager) for Pixel Notch.

Opened from the notch menu ("Wallpaper Library…"), from Settings → Wallpaper, and from the
"Pixel Wallpaper" Start Menu shortcut (PixelNotch.exe --library, forwarded to the running app).

Built-in live scenes and music wallpapers are read-only (select only). User uploads can be
added, renamed and deleted. Uses the same settings keys as the Settings window
(wallpaper, wp_uploads, wp_speed, wp_fps, wp_theme_colors, wp_pause_*); no files of its own.
"""
import os

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QIcon, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidgetItem, QMessageBox, QPushButton,
                               QSlider, QVBoxLayout, QWidget)

import config
import musicwall
import wallpaper
from settings_ui import (IMAGE_FILTER, STYLE, VIDEO_FILTER, Gallery, card, grab_blur, nice_name,
                         paint_glass)

CATS = ["All", "Live scenes", "Live Lyrics", "My uploads"]
EXTRA = """
QLineEdit { background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.14);
            border-radius: 10px; padding: 6px 12px; min-width: 180px; }
QLabel#big { font-size: 18px; font-weight: 600; }
QLabel#badge { color: rgba(255,255,255,0.7); font-size: 12px; }
QWidget#side { background: rgba(255,255,255,0.05); border-radius: 18px; }
"""


class LibraryWindow(QWidget):
    W, H = 1200, 740
    CW, CH = 232, 140

    def __init__(self, settings, on_change, wall_mgr, theme_fn):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Pixel Wallpaper")
        self.setFixedSize(self.W, self.H)
        self.s, self.on_change, self.wall, self.theme_fn = settings, on_change, wall_mgr, theme_fn
        self.blur = None
        self.drag = None
        self.thumbs = {}
        self.thumb_key = None
        self.sel = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 18, 16)
        head = QHBoxLayout()
        t = QLabel("Pixel Wallpaper")
        t.setObjectName("title")
        head.addWidget(t)
        head.addSpacing(18)
        self.cat_group = QButtonGroup(self)
        for i, c in enumerate(CATS):
            b = QPushButton(c, checkable=True, checked=i == 0)
            self.cat_group.addButton(b, i)
            head.addWidget(b)
        self.cat_group.idClicked.connect(lambda _i: self.fill())
        head.addStretch()
        self.search = QLineEdit(placeholderText="Search wallpapers")
        self.search.textChanged.connect(lambda _t: self.fill())
        head.addWidget(self.search)
        add = QPushButton("＋ Add wallpaper")
        add.setObjectName("primary")
        add.clicked.connect(self.add_dialog)
        head.addWidget(add)
        close = QPushButton("✕")
        close.setObjectName("close")
        close.clicked.connect(self.hide)
        head.addWidget(close)
        root.addLayout(head)

        body = QHBoxLayout()
        self.grid = Gallery(on_drop=self.drop)
        self.grid.setIconSize(QSize(self.CW, self.CH))
        self.grid.setGridSize(QSize(self.CW + 14, self.CH + 14))
        self.grid.currentItemChanged.connect(lambda it, _p: self.select(it.data(Qt.UserRole) if it else None))
        self.grid.itemDoubleClicked.connect(lambda it: self.apply(it.data(Qt.UserRole)))
        body.addWidget(self.grid, 1)

        side = QWidget()
        side.setObjectName("side")
        side.setFixedWidth(360)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(16, 16, 16, 16)
        self.preview = wallpaper.WallView(self.wall, offscreen=True)
        self.preview.setWindowFlags(Qt.Widget)
        self.preview.setFixedSize(328, 184)
        sl.addWidget(self.preview)
        self.p_name = QLabel("Pick a wallpaper")
        self.p_name.setObjectName("big")
        sl.addWidget(self.p_name)
        self.p_badge = QLabel("")
        self.p_badge.setObjectName("badge")
        self.p_badge.setWordWrap(True)
        sl.addWidget(self.p_badge)
        row = QHBoxLayout()
        self.b_apply = QPushButton("Set as wallpaper")
        self.b_apply.setObjectName("primary")
        self.b_apply.clicked.connect(lambda: self.apply(self.sel))
        row.addWidget(self.b_apply)
        self.b_rename = QPushButton("Rename")
        self.b_rename.clicked.connect(self.rename)
        self.b_delete = QPushButton("Delete")
        self.b_delete.clicked.connect(self.delete)
        row.addWidget(self.b_rename)
        row.addWidget(self.b_delete)
        sl.addLayout(row)
        sl.addSpacing(10)
        lab = QLabel("Customise")
        lab.setObjectName("section")
        sl.addWidget(lab)
        r1 = QHBoxLayout()
        r1.addWidget(QLabel("Speed"))
        sp = QSlider(Qt.Horizontal)
        sp.setRange(20, 250)
        sp.setValue(int(self.s["wp_speed"] * 100))
        sp.valueChanged.connect(lambda v: self.set("wp_speed", v / 100))
        r1.addWidget(sp)
        sl.addLayout(r1)
        r2 = QHBoxLayout()
        r2.addWidget(QLabel("Smoothness"))
        fps = QComboBox()
        fps.addItems(["24 fps", "30 fps", "60 fps"])
        fps.setCurrentIndex({24: 0, 30: 1, 60: 2}.get(self.s["wp_fps"], 1))
        fps.currentIndexChanged.connect(self.set_fps)
        r2.addWidget(fps)
        r2.addStretch()
        sl.addLayout(r2)
        cb = QCheckBox("Live scenes use notch theme colours")
        cb.setChecked(bool(self.s["wp_theme_colors"]))
        cb.toggled.connect(lambda v: (self.set("wp_theme_colors", v), self.fill(force=True)))
        sl.addWidget(cb)
        sl.addSpacing(10)
        lab2 = QLabel("Playback rules")
        lab2.setObjectName("section")
        sl.addWidget(lab2)
        for key, text in [("wp_pause_fullscreen", "Pause when a game / fullscreen app is open"),
                          ("wp_pause_battery", "Pause on battery")]:
            c = QCheckBox(text)
            c.setChecked(bool(self.s[key]))
            c.toggled.connect(lambda v, k=key: self.set(k, v))
            sl.addWidget(c)
        sl.addStretch()
        body.addWidget(side)
        root.addLayout(body, 1)

        foot = QHBoxLayout()
        self.state = QLabel()
        foot.addWidget(self.state)
        self.warn = QLabel("Lively Wallpaper is running: quit it (tray icon → Exit) so the two don't fight.")
        self.warn.setObjectName("warn")
        foot.addWidget(self.warn)
        foot.addStretch()
        hint = QLabel("Double-click to apply · drop a video or picture to add it")
        hint.setObjectName("hint")
        foot.addWidget(hint)
        off = QPushButton("Turn off wallpaper")
        off.clicked.connect(lambda: self.apply(""))
        foot.addWidget(off)
        root.addLayout(foot)

        self.tick = QTimer(self, interval=33)
        self.tick.timeout.connect(self.preview.update)
        acc = self.theme_fn()["accent"]
        self.setStyleSheet(STYLE.replace("ACCENT", acc if len(acc) == 7 else "#30d158") + EXTRA)

    # ------------------------------------------------------------ data
    def items(self):
        out = []
        for sid, (name, _src) in wallpaper.SHADERS.items():
            out.append({"value": "shader:" + sid, "name": name, "cat": "Live scenes", "badge": "✦ live",
                        "info": "Built-in live scene · locked. Animated on the GPU, very light on CPU."})
        for style, name in musicwall.STYLES.items():
            out.append({"value": "music:" + style, "name": name, "cat": "Live Lyrics", "badge": "♪ lyrics",
                        "info": "Built-in · locked. Follows the song playing in Spotify / YouTube / any player: "
                                "blurred cover art, clock and live synced lyrics (from lrclib.net)."})
        for u in self.s.get("wp_uploads", []):
            out.append({"value": "upload:" + u["id"], "name": u["name"], "cat": "My uploads",
                        "badge": "▶ video" if u.get("kind") != "image" else "◐ picture", "upload": u,
                        "info": "Your upload · " + ("video, loops forever" if u.get("kind") != "image"
                                                     else "picture with a slow drift")})
        return out

    def thumb(self, it, dpr):
        v = it["value"]
        if v not in self.thumbs:
            pic = None
            try:
                if v.startswith("shader:"):
                    pic = wallpaper.render_thumbnail(self.wall, v[7:], self.CW * 2, self.CH * 2)
                elif v.startswith("music:"):
                    pic = musicwall.thumbnail(v[6:], self.CW * 2, self.CH * 2)
                else:
                    pic = wallpaper.upload_picture(it["upload"])
            except Exception:
                pic = None
            self.thumbs[v] = card(it["name"], "#333", "#111", pic, it["badge"], self.CW, self.CH, dpr)
        return self.thumbs[v]

    def fill(self, force=False):
        key = (self.s["theme"], self.s["wp_theme_colors"])
        if force or key != self.thumb_key:
            self.thumb_key = key
            self.thumbs = {k: v for k, v in self.thumbs.items() if not k.startswith("shader:")}
        cat = CATS[self.cat_group.checkedId()]
        q = self.search.text().strip().lower()
        dpr = self.devicePixelRatioF()
        self.grid.blockSignals(True)
        self.grid.clear()
        for it in self.items():
            if cat != "All" and it["cat"] != cat:
                continue
            if q and q not in it["name"].lower():
                continue
            li = QListWidgetItem(QIcon(self.thumb(it, dpr)), "")
            li.setData(Qt.UserRole, it["value"])
            li.setToolTip(it["name"])
            li.setSizeHint(QSize(self.CW + 8, self.CH + 8))
            self.grid.addItem(li)
            if it["value"] == (self.sel or self.s["wallpaper"]):
                self.grid.setCurrentItem(li)
        if cat == "My uploads" and not self.s.get("wp_uploads"):
            ph = QListWidgetItem("Drop a video or picture here, or press ＋ Add wallpaper")
            ph.setFlags(Qt.NoItemFlags)
            self.grid.addItem(ph)
        self.grid.blockSignals(False)
        cur = self.grid.currentItem()
        self.select(cur.data(Qt.UserRole) if cur else self.sel)
        self.refresh_state()

    def refresh_state(self):
        cur = self.s["wallpaper"]
        self.state.setText("Active: " + wallpaper.label(self.s, cur))
        self.warn.setVisible(wallpaper.lively_running())

    # ------------------------------------------------------------ preview
    def stop_preview(self):
        if self.preview.video:
            self.preview.video.stop()
        self.preview.video = None
        self.preview.image = None
        self.preview.music_state = None

    def select(self, value):
        self.sel = value
        self.stop_preview()
        it = next((x for x in self.items() if x["value"] == value), None)
        if not it:
            self.preview.src = ("off", None)
            self.p_name.setText("Pick a wallpaper")
            self.p_badge.setText("")
            for b in (self.b_apply, self.b_rename, self.b_delete):
                b.setEnabled(False)
            self.preview.update()
            return
        if value.startswith("shader:"):
            self.preview.src = ("shader", value[7:])
        elif value.startswith("music:"):
            self.preview.src = ("music", value[6:])
            self.preview.music_state = musicwall.demo_state()
        else:
            u = it["upload"]
            path = os.path.join(config.WALL_DIR, u["file"])
            if u.get("kind") == "image":
                self.preview.image = QImage(path)
                self.preview.src = ("image", path)
            else:
                self.preview.video = wallpaper.VideoSource(path, 656, 368)
                self.preview.src = ("video", path)
        self.p_name.setText(it["name"])
        self.p_badge.setText(it["info"])
        self.b_apply.setEnabled(True)
        self.b_apply.setText("✓ Active" if value == self.s["wallpaper"] else "Set as wallpaper")
        is_up = value.startswith("upload:")
        self.b_rename.setEnabled(is_up)
        self.b_delete.setEnabled(is_up)
        self.preview.update()

    # ------------------------------------------------------------ actions
    def set(self, key, value):
        self.s[key] = value
        self.s.save()
        self.on_change()

    def set_fps(self, i):
        self.set("wp_fps", [24, 30, 60][i])
        if self.wall.views:
            self.wall.timer.start(int(1000 / self.s["wp_fps"]))

    def apply(self, value):
        self.set("wallpaper", value or "")
        self.refresh_state()
        self.select(self.sel)

    def add_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Add wallpaper", os.path.expanduser("~\\Videos"),
                                              f"Videos & pictures ({VIDEO_FILTER} {IMAGE_FILTER})")
        if path:
            self.add(path)

    def drop(self, md):
        for url in md.urls() if md.hasUrls() else []:
            if url.isLocalFile() and os.path.isfile(url.toLocalFile()):
                self.add(url.toLocalFile())
                return

    def add(self, path):
        self.state.setText("Copying…")
        QApplication.processEvents()
        u = wallpaper.add_upload(self.s, path, nice_name(path, "My wallpaper"))
        if not u:
            self.state.setText("That file type isn't supported")
            return
        self.sel = "upload:" + u["id"]
        self.cat_group.button(3).setChecked(True)
        self.apply(self.sel)
        self.fill()

    def rename(self):
        if not (self.sel or "").startswith("upload:"):
            return
        it = next((x for x in self.items() if x["value"] == self.sel), None)
        name, ok = QInputDialog.getText(self, "Rename", "Wallpaper name:", text=it["name"] if it else "")
        if ok and name.strip():
            wallpaper.rename_upload(self.s, self.sel[7:], name)
            self.thumbs.pop(self.sel, None)
            self.fill()

    def delete(self):
        if not (self.sel or "").startswith("upload:"):
            return                                   # built-ins can never be deleted
        it = next((x for x in self.items() if x["value"] == self.sel), None)
        if QMessageBox.question(self, "Delete wallpaper",
                                f"Delete “{it['name'] if it else ''}” from your uploads?\n"
                                "Your original file is not touched.") != QMessageBox.Yes:
            return
        self.stop_preview()
        wallpaper.delete_upload(self.s, self.sel[7:])
        self.on_change()
        self.thumbs.pop(self.sel, None)
        self.sel = None
        self.fill()

    # ------------------------------------------------------------ window
    def open(self):
        g = QGuiApplication.primaryScreen().availableGeometry()
        if not self.isVisible():
            self.move(g.x() + (g.width() - self.W) // 2, g.y() + (g.height() - self.H) // 2)
            self.blur = grab_blur(self.x(), self.y(), self.W, self.H)
        self.show()
        self.raise_()
        self.activateWindow()
        self.fill()
        self.tick.start()

    def hideEvent(self, e):
        self.tick.stop()
        self.stop_preview()
        super().hideEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 22, 22)
        t = self.theme_fn()
        paint_glass(p, path, r, self.blur, t["tint"], max(0.7, self.s["glass"]), t["accent"], t["accent2"])

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() < 60:
            self.drag = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self.drag is not None:
            self.move(e.globalPosition().toPoint() - self.drag)

    def mouseReleaseEvent(self, e):
        if self.drag is not None:
            self.drag = None
            self.setWindowOpacity(0)
            QApplication.processEvents()
            self.blur = grab_blur(self.x(), self.y(), self.W, self.H)
            self.setWindowOpacity(1)
            self.update()
