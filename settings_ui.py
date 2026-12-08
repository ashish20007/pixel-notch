"""Settings window + glass helper for Pixel Notch.

Built-in themes and live wallpapers are read-only: they can only be selected.
Everything the user adds goes into its own "My Uploads" section (themes) and
"My wallpapers" list, where items can be renamed or deleted.
"""
import os
import shutil
import threading
import time

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QIcon, QImage, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSlider,
                               QStackedWidget, QVBoxLayout, QWidget)

import art
import config
import themes
import video
import musicwall
import wallpaper

FONT = "Segoe UI Variable Display"
IMAGE_FILTER = "*.png *.jpg *.jpeg *.webp *.bmp"
VIDEO_FILTER = "*.gif *.mp4 *.webm *.mov *.mkv *.avi *.m4v *.wmv"


# ---------- glass ----------
def grab_blur(x, y, w, h):
    """Screenshot the desktop area (logical coords on primary screen) and blur it heavily."""
    scr = QGuiApplication.primaryScreen()
    g = scr.geometry()
    pm = scr.grabWindow(0, x - g.x(), y - g.y(), w, h)
    if pm.isNull():
        return None
    dpr = pm.devicePixelRatio()
    img = pm.toImage()
    W, H = img.width(), img.height()
    for f in (6, 14):  # two down/up passes = smooth, cheap gaussian-ish blur
        small = img.scaled(max(1, W // f), max(1, H // f), Qt.IgnoreAspectRatio,
                           Qt.SmoothTransformation)
        img = small.scaled(W, H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    out = QPixmap.fromImage(img)
    out.setDevicePixelRatio(dpr)
    return out


def paint_glass(p, path, rect, blur, tint, strength, accent=None, accent2=None, blur_at=None):
    """Blurred backdrop + tint + soft glows + top highlight + hairline border."""
    p.save()
    p.setClipPath(path)
    if blur is not None:
        p.drawPixmap(blur_at or QPointF(0, 0), blur)
    t = QColor(tint)
    t.setAlphaF(max(0.0, min(1.0, strength)))
    p.fillPath(path, t)
    if accent:
        for col, cx, cy in ((accent, rect.left() + rect.width() * 0.15, rect.top()),
                            (accent2 or accent, rect.right() - rect.width() * 0.1, rect.bottom())):
            g = QColor(col)
            for i in range(10, 0, -1):
                g.setAlpha(int(5 * (1 - i / 11)) + 1)
                rr = rect.height() * 0.15 * i
                p.setPen(Qt.NoPen)
                p.setBrush(g)
                p.drawEllipse(QPointF(cx, cy), rr * 1.4, rr)
    hl = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.5))
    hl.setColorAt(0, QColor(255, 255, 255, 26))
    hl.setColorAt(1, QColor(255, 255, 255, 0))
    p.fillPath(path, hl)
    p.restore()
    p.setPen(QPen(QColor(255, 255, 255, 38), 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)


# ---------- thumbnails ----------
def cover(pm, w, h):
    s = pm.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    return s.copy((s.width() - w) // 2, max(0, (s.height() - h) // 4), w, h)


def card(name, accent, accent2, pic=None, badge=None, w=176, h=108, dpr=1.0):
    """Rounded gallery card: picture (PIL or QImage) or gradient, name, optional badge."""
    W, H = int(w * dpr), int(h * dpr)
    pm = QPixmap(W, H)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, W, H), 14 * dpr, 14 * dpr)
    p.setClipPath(path)
    g = QLinearGradient(0, 0, W, H)
    g.setColorAt(0, QColor(accent))
    g.setColorAt(1, QColor(accent2))
    p.fillRect(0, 0, W, H, g)
    p.fillRect(0, 0, W, H, QColor(0, 0, 0, 70))
    if pic is not None:
        src = QPixmap()
        if isinstance(pic, QImage):
            src = QPixmap.fromImage(pic)
        else:
            src.loadFromData(art.to_png(art.cover(pic, W, H, 0.4)))
        src.setDevicePixelRatio(1.0)          # grabbed GL frames carry the screen DPR; we want raw pixels
        if not src.isNull():
            p.drawPixmap(0, 0, cover(src, W, H))
    shade = QLinearGradient(0, H * 0.45, 0, H)
    shade.setColorAt(0, QColor(0, 0, 0, 0))
    shade.setColorAt(1, QColor(0, 0, 0, 200))
    p.fillRect(0, 0, W, H, shade)
    f = QFont(FONT)
    f.setPixelSize(int(13 * dpr))
    f.setWeight(QFont.DemiBold)
    p.setFont(f)
    p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(10 * dpr, 0, W - 20 * dpr, H - 9 * dpr), Qt.AlignLeft | Qt.AlignBottom, name)
    if badge:
        f.setPixelSize(int(10 * dpr))
        f.setWeight(QFont.Normal)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 210))
        p.drawText(QRectF(10 * dpr, 8 * dpr, W - 20 * dpr, 20 * dpr), Qt.AlignLeft, badge)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def theme_thumb(t, dpr=1.0, blend=0.25):
    is_vid = themes.is_custom(t["id"]) and video.has_video(t["id"])
    try:
        pic = video.first_frame(t["id"]) if is_vid else art.thumb_picture(t, int(176 * dpr), int(108 * dpr), blend)
    except Exception:
        pic = None
    badge = ("▶ video" if is_vid else "★ upload") if themes.is_custom(t["id"]) else None
    return card(t["name"], t["accent"], t["accent2"], pic, badge, dpr=dpr)


def qimage_bytes(img):
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def nice_name(path, fallback):
    stem = os.path.splitext(os.path.basename(path or ""))[0].replace("_", " ").replace("-", " ").strip()
    return (stem[:28].title() if stem else fallback)


# ---------- gallery list (drops = new upload, never edits a built-in) ----------
class Gallery(QListWidget):
    def __init__(self, on_drop=None, rows=None):
        super().__init__()
        self.on_drop = on_drop
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setIconSize(QSize(176, 108))
        self.setGridSize(QSize(190, 122))
        self.setSpacing(4)
        self.setSelectionMode(QListWidget.SingleSelection)
        if rows:
            self.setFixedHeight(rows * 124 + 8)
        if on_drop:
            self.setAcceptDrops(True)
            self.viewport().setAcceptDrops(True)
            self.setDropIndicatorShown(False)

    def dragEnterEvent(self, e):
        if self.on_drop and (e.mimeData().hasUrls() or e.mimeData().hasImage()):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if self.on_drop:
            e.acceptProposedAction()

    def dropEvent(self, e):
        if self.on_drop:
            self.on_drop(e.mimeData())
            e.acceptProposedAction()


STYLE = """
QWidget { color: #ffffff; font-family: 'Segoe UI Variable Display'; font-size: 13px; }
QLabel#title { font-size: 20px; font-weight: 600; }
QLabel#section { font-size: 14px; font-weight: 600; color: rgba(255,255,255,0.85); }
QLabel#hint { color: rgba(255,255,255,0.55); font-size: 12px; }
QLabel#warn { color: #ffcc66; font-size: 12px; }
QPushButton { background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.12);
              border-radius: 10px; padding: 7px 14px; }
QPushButton:hover { background: rgba(255,255,255,0.16); }
QPushButton:disabled { color: rgba(255,255,255,0.3); background: rgba(255,255,255,0.03); }
QPushButton:checked { background: ACCENT; color: #000000; border-color: transparent; }
QPushButton#primary { background: ACCENT; color: #000000; border-color: transparent; font-weight: 600; }
QPushButton#close { background: transparent; border: none; font-size: 16px; padding: 4px 10px; }
QPushButton#close:hover { background: rgba(255,80,80,0.6); }
QListWidget { background: transparent; border: none; outline: none; }
QListWidget::item { border-radius: 16px; padding: 2px; color: transparent; }
QListWidget::item:selected { background: rgba(255,255,255,0.18); border: 2px solid ACCENT; }
QListWidget::item:hover { background: rgba(255,255,255,0.08); }
QComboBox, QDoubleSpinBox { background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.14);
              border-radius: 8px; padding: 5px 10px; min-width: 150px; }
QComboBox QAbstractItemView { background: #1c1c1e; selection-background-color: ACCENT; }
QSlider::groove:horizontal { height: 4px; background: rgba(255,255,255,0.15); border-radius: 2px; }
QSlider::sub-page:horizontal { background: ACCENT; border-radius: 2px; }
QSlider::handle:horizontal { background: #ffffff; width: 16px; margin: -6px 0; border-radius: 8px; }
QCheckBox::indicator { width: 36px; height: 20px; border-radius: 10px; background: rgba(255,255,255,0.18); }
QCheckBox::indicator:checked { background: ACCENT; }
QScrollBar:vertical { background: transparent; width: 8px; }
QScrollBar::handle:vertical { background: rgba(255,255,255,0.25); border-radius: 4px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""


class SettingsWindow(QWidget):
    W, H = 860, 640

    def __init__(self, settings, on_change, autostart_get, autostart_set, wall_mgr=None, open_library=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Pixel Notch Settings")
        self.setFixedSize(self.W, self.H)
        self.s = settings
        self.on_change = on_change
        self.wall = wall_mgr
        self.open_library = open_library
        self.autostart_get, self.autostart_set = autostart_get, autostart_set
        self.blur = None
        self.drag = None
        self._job = None
        self.wall_thumbs_key = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 18, 18)
        head = QHBoxLayout()
        title = QLabel("Pixel Notch")
        title.setObjectName("title")
        head.addWidget(title)
        head.addSpacing(16)
        self.tab_group = QButtonGroup(self)
        for i, name in enumerate(["Themes", "Wallpaper", "Dock", "Taskbar", "General", "Lyrics"]):
            b = QPushButton(name, checkable=True, checked=i == 0)
            self.tab_group.addButton(b, i)
            head.addWidget(b)
        head.addStretch()
        close = QPushButton("✕")
        close.setObjectName("close")
        close.clicked.connect(self.hide)
        head.addWidget(close)
        root.addLayout(head)

        self.stack = QStackedWidget()
        self.tab_group.idClicked.connect(self.show_tab)
        root.addWidget(self.stack)
        self.stack.addWidget(self.build_themes())
        self.stack.addWidget(self.build_wallpaper())
        self.stack.addWidget(self.build_dock())
        self.stack.addWidget(self.build_taskbar())
        self.stack.addWidget(self.build_general())
        self.stack.addWidget(self.build_lyrics())
        self.restyle()
        self.fill_themes("All")

    # ================================================================ THEMES
    def build_themes(self):
        tp = QWidget()
        tl = QVBoxLayout(tp)
        tl.setContentsMargins(0, 8, 0, 0)
        cats = QHBoxLayout()
        self.cat_group = QButtonGroup(self)
        for i, c in enumerate(themes.CATEGORIES):
            b = QPushButton(c, checkable=True, checked=i == 0)
            self.cat_group.addButton(b, i)
            cats.addWidget(b)
        cats.addStretch()
        self.cat_group.idClicked.connect(lambda i: self.fill_themes(themes.CATEGORIES[i]))
        tl.addLayout(cats)
        self.list = Gallery(on_drop=self.upload_mime)
        self.list.itemClicked.connect(self.pick_theme)
        self.list.currentItemChanged.connect(lambda *_: self.update_buttons())
        tl.addWidget(self.list, 1)
        bar = QHBoxLayout()
        self.sel_label = QLabel()
        bar.addWidget(self.sel_label, 1)
        self.b_upload = QPushButton("＋ Upload picture / video")
        self.b_upload.setObjectName("primary")
        self.b_upload.clicked.connect(self.upload_file)
        self.b_paste = QPushButton("Paste")
        self.b_paste.clicked.connect(lambda: self.upload_mime(QApplication.clipboard().mimeData()))
        self.b_rename = QPushButton("Rename")
        self.b_rename.clicked.connect(self.rename_upload)
        self.b_delete = QPushButton("Delete")
        self.b_delete.clicked.connect(self.delete_upload)
        for b in (self.b_upload, self.b_paste, self.b_rename, self.b_delete):
            bar.addWidget(b)
        tl.addLayout(bar)
        hint = QLabel("Built-in themes are locked. Your pictures and videos (drop them anywhere here) become "
                      "new themes in My Uploads; the panel colours are picked from your upload.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        tl.addWidget(hint)
        return tp

    def theme(self):
        return themes.get(self.s["theme"])

    def fill_themes(self, cat):
        self.list.clear()
        dpr = self.devicePixelRatioF()
        for t in themes.all_themes():
            if cat != "All" and t["cat"] != cat:
                continue
            it = QListWidgetItem(QIcon(theme_thumb(t, dpr, self.s["art_blend"])), "")
            it.setData(Qt.UserRole, t["id"])
            it.setToolTip(t["name"] + ("" if themes.is_custom(t["id"]) else "  (built-in)"))
            it.setSizeHint(QSize(184, 116))
            self.list.addItem(it)
            if t["id"] == self.s["theme"]:
                self.list.setCurrentItem(it)
        if cat == themes.UPLOADS and self.list.count() == 0:
            self.sel_label.setText("No uploads yet: drop a picture or video here")
        self.update_buttons()

    def current_cat(self):
        return themes.CATEGORIES[max(0, self.cat_group.checkedId())]

    def selected_id(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def update_buttons(self):
        custom = themes.is_custom(self.selected_id())
        self.b_rename.setEnabled(custom)
        self.b_delete.setEnabled(custom)

    def pick_theme(self, it):
        self.set("theme", it.data(Qt.UserRole))

    def show_uploads(self, select=None):
        self.cat_group.button(themes.CATEGORIES.index(themes.UPLOADS)).setChecked(True)
        self.fill_themes(themes.UPLOADS)
        if select:
            for i in range(self.list.count()):
                if self.list.item(i).data(Qt.UserRole) == select:
                    self.list.setCurrentRow(i)

    # ----- uploads -----
    def upload_mime(self, md):
        if md.hasUrls():
            for url in md.urls():
                if url.isLocalFile() and os.path.isfile(url.toLocalFile()):
                    self.upload_path(url.toLocalFile())
                    return
        if md.hasImage():
            img = QImage(md.imageData())
            if not img.isNull():
                self.new_image_theme(qimage_bytes(img), "Pasted picture")
                return
        urls = [u.toString() for u in md.urls() if u.scheme() in ("http", "https")] if md.hasUrls() else []
        if not urls and md.hasText() and md.text().strip().startswith("http"):
            urls = [md.text().strip()]
        for u in urls:
            self.sel_label.setText("Downloading…")
            QApplication.processEvents()
            try:
                self.new_image_theme(config.download_image(u), nice_name(u.split("?")[0], "Web picture"))
                return
            except Exception:
                self.sel_label.setText("Download failed. Save the file and use Upload.")

    def upload_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Upload picture or video", os.path.expanduser("~\\Pictures"),
                                              f"Pictures & videos ({IMAGE_FILTER} {VIDEO_FILTER})")
        if path:
            self.upload_path(path)

    def upload_path(self, path):
        if video.is_video(path):
            self.new_video_theme(path)
        else:
            with open(path, "rb") as f:
                self.new_image_theme(f.read(), nice_name(path, "My picture"))

    def new_image_theme(self, data, name):
        try:
            from PIL import Image
            import io
            im = Image.open(io.BytesIO(data))
            im.load()
        except Exception:
            self.sel_label.setText("Could not read that picture")
            return
        a, b, tint = art.palette_from(im)
        t = themes.add_custom(name, a, b, tint, "image")
        config.save_theme_image(t["id"], pil=im)
        self.sel_label.setText(f"Added “{t['name']}” to My Uploads")
        self.set("theme", t["id"])
        self.show_uploads(t["id"])

    def new_video_theme(self, path):
        if self._job and not self._job["done"]:
            self.sel_label.setText("Still processing the last video…")
            return
        self.sel_label.setText("Reading video…")
        QApplication.processEvents()
        frame = video.grab_frame(path)
        if frame is None:
            self.sel_label.setText("Could not read that video (is ffmpeg available?)")
            return
        a, b, tint = art.palette_from(frame)
        t = themes.add_custom(nice_name(path, "My video"), a, b, tint, "video")
        frame.save(config.theme_image_path(t["id"]))          # still fallback when video is off
        self.run_video_job(t, lambda prog: video.import_video(t, path, self.s["art_blend"], prog))

    def run_video_job(self, t, fn):
        job = {"t": t, "p": 0.0, "done": False, "err": None}
        self._job = job

        def work():
            try:
                fn(lambda x: job.__setitem__("p", x))
            except Exception as e:
                job["err"] = str(e)
            job["done"] = True

        threading.Thread(target=work, daemon=True).start()
        self._job_timer = QTimer(self, interval=150)
        self._job_timer.timeout.connect(self.poll_job)
        self._job_timer.start()

    def poll_job(self):
        job = self._job
        name = job["t"]["name"]
        if not job["done"]:
            self.sel_label.setText(f"Processing “{name}”… {int(job['p'] * 100)}%")
            return
        self._job_timer.stop()
        if job["err"]:
            self.sel_label.setText("Video failed: " + job["err"][:60])
            return
        self.sel_label.setText(f"Video theme “{name}” ready")
        self.set("theme", job["t"]["id"])
        self.show_uploads(job["t"]["id"])

    def rename_upload(self):
        tid = self.selected_id()
        if not themes.is_custom(tid):
            return
        name, ok = QInputDialog.getText(self, "Rename", "Theme name:", text=themes.get(tid)["name"])
        if ok and name.strip():
            themes.update_custom(tid, name=name.strip()[:28])
            self.show_uploads(tid)
            self.on_change()

    def delete_upload(self):
        tid = self.selected_id()
        if not themes.is_custom(tid):
            return                                       # built-ins can't be deleted
        name = themes.get(tid)["name"]
        if QMessageBox.question(self, "Delete upload",
                                f"Delete “{name}” from My Uploads?\nYour original file is not touched.") \
                != QMessageBox.Yes:
            return
        video.remove(tid)
        try:
            os.remove(config.theme_image_path(tid))
        except OSError:
            pass
        themes.delete_custom(tid)
        if self.s["theme"] == tid:
            self.set("theme", "default")
        self.show_uploads()
        self.on_change()

    def blend_changed(self):
        self.fill_themes(self.current_cat())
        t = self.theme()
        meta = video.read_meta(t["id"]) if themes.is_custom(t["id"]) else None
        if meta and abs(meta.get("blend", -1) - self.s["art_blend"]) > 0.01 and not (self._job and not self._job["done"]):
            self.run_video_job(t, lambda prog: video.reprocess(t, self.s["art_blend"], prog))

    # ================================================================ WALLPAPER
    def build_wallpaper(self):
        wp = QWidget()
        wl = QVBoxLayout(wp)
        wl.setContentsMargins(0, 8, 0, 0)
        self.wp_warn = QLabel("Lively Wallpaper is running. Quit it (tray icon → Exit) before using Pixel Notch "
                              "wallpapers, or the two will fight over the desktop.")
        self.wp_warn.setObjectName("warn")
        self.wp_warn.setWordWrap(True)
        wl.addWidget(self.wp_warn)
        top = QHBoxLayout()
        lab = QLabel("Live wallpapers")
        lab.setObjectName("section")
        top.addWidget(lab)
        top.addStretch()
        self.wp_state = QLabel()
        top.addWidget(self.wp_state)
        off = QPushButton("Turn off")
        off.clicked.connect(lambda: self.set_wallpaper(""))
        top.addWidget(off)
        if self.open_library:
            lib = QPushButton("Open Wallpaper Library")
            lib.setObjectName("primary")
            lib.clicked.connect(lambda: (self.hide(), self.open_library()))
            top.addWidget(lib)
        wl.addLayout(top)
        self.wp_list = Gallery(rows=2)
        self.wp_list.itemClicked.connect(lambda it: self.set_wallpaper(it.data(Qt.UserRole)))
        wl.addWidget(self.wp_list)

        top2 = QHBoxLayout()
        lab2 = QLabel("My wallpapers")
        lab2.setObjectName("section")
        top2.addWidget(lab2)
        top2.addStretch()
        up = QPushButton("＋ Upload video / picture")
        up.setObjectName("primary")
        up.clicked.connect(self.upload_wallpaper)
        top2.addWidget(up)
        self.wb_rename = QPushButton("Rename")
        self.wb_rename.clicked.connect(self.rename_wallpaper)
        self.wb_delete = QPushButton("Delete")
        self.wb_delete.clicked.connect(self.delete_wallpaper)
        top2.addWidget(self.wb_rename)
        top2.addWidget(self.wb_delete)
        wl.addLayout(top2)
        self.wu_list = Gallery(on_drop=self.drop_wallpaper, rows=1)
        self.wu_list.itemClicked.connect(lambda it: self.set_wallpaper(it.data(Qt.UserRole)))
        self.wu_list.currentItemChanged.connect(lambda *_: self.update_wall_buttons())
        wl.addWidget(self.wu_list)

        opts = QHBoxLayout()
        fps = QComboBox()
        fps.addItems(["24 fps", "30 fps", "60 fps"])
        fps.setCurrentIndex({24: 0, 30: 1, 60: 2}.get(self.s["wp_fps"], 1))
        fps.currentIndexChanged.connect(lambda i: self.set_wall_opt("wp_fps", [24, 30, 60][i]))
        opts.addWidget(QLabel("Smoothness"))
        opts.addWidget(fps)
        opts.addSpacing(14)
        opts.addWidget(QLabel("Speed"))
        sp = QSlider(Qt.Horizontal)
        sp.setRange(20, 250)
        sp.setValue(int(self.s["wp_speed"] * 100))
        sp.setFixedWidth(150)
        sp.valueChanged.connect(lambda v: self.set("wp_speed", v / 100))
        opts.addWidget(sp)
        opts.addStretch()
        wl.addLayout(opts)
        opts2 = QHBoxLayout()
        for key, label in [("wp_theme_colors", "Match notch theme colours"),
                           ("wp_pause_fullscreen", "Pause when a fullscreen app/game is open"),
                           ("wp_pause_battery", "Pause on battery")]:
            cb = QCheckBox(label)
            cb.setChecked(bool(self.s[key]))
            cb.toggled.connect(lambda v, k=key: self.set_wall_opt(k, v))
            opts2.addWidget(cb)
        opts2.addStretch()
        wl.addLayout(opts2)
        wl.addStretch()
        return wp

    def show_tab(self, i):
        self.stack.setCurrentIndex(i)
        b = self.tab_group.button(i)
        if b is not None and not b.isChecked():
            b.setChecked(True)
        if i == 1:
            self.fill_wallpapers()
        if i == 2:
            self.fill_dock()
        if i == 3:
            self.fill_taskbar()
        if i == 5:
            self.fill_lyrics()

    def fill_wallpapers(self):
        self.wp_warn.setVisible(wallpaper.lively_running())
        dpr = self.devicePixelRatioF()
        key = (self.s["theme"], self.s["wp_theme_colors"])
        if self.wall is not None and key != self.wall_thumbs_key:
            self.wall_thumbs_key = key
            self.wp_list.clear()
            for sid, (name, _src) in wallpaper.SHADERS.items():
                try:
                    img = wallpaper.render_thumbnail(self.wall, sid)
                except Exception:
                    img = None
                it = QListWidgetItem(QIcon(card(name, "#333", "#111", img, "✦ live", dpr=dpr)), "")
                it.setData(Qt.UserRole, "shader:" + sid)
                it.setToolTip(name + "  (built-in)")
                it.setSizeHint(QSize(184, 116))
                self.wp_list.addItem(it)
            for style, name in musicwall.STYLES.items():
                it = QListWidgetItem(QIcon(card(name, "#333", "#111", musicwall.thumbnail(style, 352, 216),
                                                "♪ music", dpr=dpr)), "")
                it.setData(Qt.UserRole, "music:" + style)
                it.setToolTip(name + "  (built-in, follows the song that is playing)")
                it.setSizeHint(QSize(184, 116))
                self.wp_list.addItem(it)
        self.wu_list.clear()
        for u in self.s.get("wp_uploads", []):
            pic = wallpaper.upload_picture(u)
            it = QListWidgetItem(QIcon(card(u["name"], "#333", "#111", pic,
                                            "▶ video" if u.get("kind") != "image" else "◐ picture", dpr=dpr)), "")
            it.setData(Qt.UserRole, "upload:" + u["id"])
            it.setSizeHint(QSize(184, 116))
            self.wu_list.addItem(it)
        if not self.s.get("wp_uploads"):
            ph = QListWidgetItem("Drop a video or picture here")
            ph.setFlags(Qt.NoItemFlags)
            self.wu_list.addItem(ph)
        self.mark_wallpaper()
        self.update_wall_buttons()

    def mark_wallpaper(self):
        cur = self.s["wallpaper"]
        for lst in (self.wp_list, self.wu_list):
            lst.clearSelection()
            for i in range(lst.count()):
                if lst.item(i).data(Qt.UserRole) == cur:
                    lst.setCurrentRow(i)
        lab = wallpaper.label(self.s, cur)
        self.wp_state.setText(lab if not cur else "On: " + lab)

    def find_upload(self, uid):
        return next((u for u in self.s.get("wp_uploads", []) if u["id"] == uid), None)

    def selected_wall_upload(self):
        it = self.wu_list.currentItem()
        d = it.data(Qt.UserRole) if it else None
        return self.find_upload(d[7:]) if d and d.startswith("upload:") else None

    def update_wall_buttons(self):
        ok = self.selected_wall_upload() is not None
        self.wb_rename.setEnabled(ok)
        self.wb_delete.setEnabled(ok)

    def set_wallpaper(self, value):
        self.set("wallpaper", value or "")
        self.mark_wallpaper()

    def set_wall_opt(self, key, value):
        self.set(key, value)
        if key == "wp_theme_colors":
            self.fill_wallpapers()
        if key == "wp_fps" and self.wall is not None and self.wall.views:
            self.wall.timer.start(int(1000 / value))

    def upload_wallpaper(self):
        path, _ = QFileDialog.getOpenFileName(self, "Upload wallpaper", os.path.expanduser("~\\Videos"),
                                              f"Videos & pictures ({VIDEO_FILTER} {IMAGE_FILTER})")
        if path:
            self.add_wallpaper(path)

    def drop_wallpaper(self, md):
        for url in md.urls() if md.hasUrls() else []:
            if url.isLocalFile() and os.path.isfile(url.toLocalFile()):
                self.add_wallpaper(url.toLocalFile())
                return

    def add_wallpaper(self, path):
        self.wp_state.setText("Copying…")
        QApplication.processEvents()
        u = wallpaper.add_upload(self.s, path, nice_name(path, "My wallpaper"))
        if not u:
            self.wp_state.setText("Unsupported file")
            return
        self.set_wallpaper("upload:" + u["id"])
        self.fill_wallpapers()

    def rename_wallpaper(self):
        u = self.selected_wall_upload()
        if not u:
            return
        name, ok = QInputDialog.getText(self, "Rename", "Wallpaper name:", text=u["name"])
        if ok and name.strip():
            wallpaper.rename_upload(self.s, u["id"], name)
            self.fill_wallpapers()

    def delete_wallpaper(self):
        u = self.selected_wall_upload()
        if not u:
            return
        if QMessageBox.question(self, "Delete wallpaper",
                                f"Delete “{u['name']}” from My wallpapers?\nYour original file is not touched.") \
                != QMessageBox.Yes:
            return
        wallpaper.delete_upload(self.s, u["id"])
        self.on_change()
        self.fill_wallpapers()

    # ================================================================ DOCK
    # ================================================================ LYRICS
    LY_COLORS = [("Auto (from the album cover)", ""), ("Pink", "#ff4f8b"), ("Red", "#ff3b3b"), ("Orange", "#ff9f1c"),
                 ("Gold", "#ffd23f"), ("Green", "#3ddc84"), ("Cyan", "#22d3ee"), ("Blue", "#4f8bff"),
                 ("Purple", "#a855f7"), ("White", "#ffffff"), ("Custom…", None)]

    def build_lyrics(self):
        lp = QWidget()
        ll = QVBoxLayout(lp)
        ll.setContentsMargins(0, 8, 0, 0)
        top = QHBoxLayout()
        lab = QLabel("Live Lyrics style")
        lab.setObjectName("section")
        top.addWidget(lab)
        top.addStretch()
        self.ly_state = QLabel()
        top.addWidget(self.ly_state)
        off = QPushButton("Turn off")
        off.clicked.connect(lambda: (self.set("wallpaper", ""), self.mark_lyrics()))
        top.addWidget(off)
        ll.addLayout(top)
        self.ly_list = Gallery(rows=2)
        self.ly_list.itemClicked.connect(lambda it: (self.set("wallpaper", it.data(Qt.UserRole)), self.mark_lyrics()))
        ll.addWidget(self.ly_list)

        form = QFormLayout()
        form.setContentsMargins(4, 10, 4, 4)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignLeft)
        self.ly_size = QSlider(Qt.Horizontal)
        self.ly_size.setRange(70, 150)
        self.ly_size.setFixedWidth(240)
        self.ly_size.setValue(int(self.s["ly_size"] * 100))
        self.ly_size_lab = QLabel()
        self.ly_size.valueChanged.connect(lambda v: (self.ly_size_lab.setText(f"{v}%"), self.set("ly_size", v / 100)))
        row = QHBoxLayout()
        row.addWidget(self.ly_size)
        row.addWidget(self.ly_size_lab)
        row.addStretch()
        form.addRow("Text size", row)

        self.ly_color = QComboBox()
        for name, _hex in self.LY_COLORS:
            self.ly_color.addItem(name)
        self.ly_color.setFixedWidth(260)
        self.ly_color.activated.connect(self.ly_color_changed)
        form.addRow("Lyrics colour", self.ly_color)

        self.ly_bright = QSlider(Qt.Horizontal)
        self.ly_bright.setRange(30, 150)
        self.ly_bright.setFixedWidth(240)
        self.ly_bright.setValue(int(self.s["ly_bright"] * 100))
        self.ly_bright.valueChanged.connect(lambda v: self.set("ly_bright", v / 100))
        form.addRow("Background brightness", self.ly_bright)

        self.ly_clock = QCheckBox()
        self.ly_clock.setChecked(bool(self.s["ly_clock"]))
        self.ly_clock.toggled.connect(lambda v: self.set("ly_clock", v))
        form.addRow("Show the clock", self.ly_clock)

        self.ly_offset = QDoubleSpinBox()
        self.ly_offset.setRange(-5.0, 5.0)
        self.ly_offset.setSingleStep(0.25)
        self.ly_offset.setSuffix(" s")
        self.ly_offset.setFixedWidth(140)
        self.ly_offset.setValue(float(self.s["ly_offset"]))
        self.ly_offset.valueChanged.connect(lambda v: self.set("ly_offset", round(v, 2)))
        form.addRow("Lyrics timing (+ = show earlier)", self.ly_offset)
        ll.addLayout(form)
        hint = QLabel("Works with any song playing in Spotify or YouTube (Chrome / Edge). Lyrics come from lrclib.net. "
                      "If lyrics run late or early, nudge the timing.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        ll.addWidget(hint)
        ll.addStretch()
        return lp

    def fill_lyrics(self):
        if self.ly_list.count() == 0:
            dpr = self.devicePixelRatioF()
            for style, name in musicwall.STYLES.items():
                it = QListWidgetItem(QIcon(card(name.replace("Live Lyrics · ", ""), "#333", "#111",
                                                musicwall.thumbnail(style, 352, 216), "♪ lyrics", dpr=dpr)), "")
                it.setData(Qt.UserRole, "music:" + style)
                it.setToolTip(name)
                it.setSizeHint(QSize(184, 116))
                self.ly_list.addItem(it)
        self.ly_size_lab.setText(f"{self.ly_size.value()}%")
        cur = self.s["ly_color"]
        idx = next((k for k, (_n, h) in enumerate(self.LY_COLORS) if h == cur), len(self.LY_COLORS) - 1)
        self.ly_color.setCurrentIndex(idx)
        self.mark_lyrics()

    def mark_lyrics(self):
        cur = self.s["wallpaper"]
        self.ly_list.clearSelection()
        for i in range(self.ly_list.count()):
            if self.ly_list.item(i).data(Qt.UserRole) == cur:
                self.ly_list.setCurrentRow(i)
        on = str(cur).startswith("music:")
        self.ly_state.setText("On: " + musicwall.STYLES.get(cur[6:], "").replace("Live Lyrics · ", "") if on
                              else "Live Lyrics is off")

    def ly_color_changed(self, i):
        hexv = self.LY_COLORS[i][1]
        if hexv is None:
            c = QColorDialog.getColor(QColor(self.s["ly_color"] or "#ff4f8b"), self, "Lyrics colour")
            if not c.isValid():
                self.fill_lyrics()
                return
            hexv = c.name()
        self.set("ly_color", hexv)

    def build_dock(self):
        dp = QWidget()
        dl = QVBoxLayout(dp)
        dl.setContentsMargins(0, 8, 0, 0)
        row = QHBoxLayout()
        for key, label in [("dock_on", "Show the dock"), ("dock_magnify", "Magnify on hover"),
                           ("dock_smart", "Smart hide (when a window touches it)"),
                           ("dock_autohide", "Always auto-hide")]:
            cb = QCheckBox(label)
            cb.setChecked(bool(self.s[key]))
            cb.toggled.connect(lambda v, k=key: self.set(k, v))
            row.addWidget(cb)
        row.addStretch()
        dl.addLayout(row)
        blur = QCheckBox("Live blur behind the bar (the dock won't show in screen recordings/screenshots)")
        blur.setChecked(bool(self.s["dock_blur"]))
        blur.toggled.connect(lambda v: self.set("dock_blur", v))
        dl.addWidget(blur)
        sl = QHBoxLayout()
        for key, label, lo, hi, div in [("dock_size", "Icon size", 36, 80, 1), ("dock_mag", "Magnification", 120, 220, 100),
                                        ("dock_glass", "Glass tint", 5, 90, 100)]:
            sl.addWidget(QLabel(label))
            s = QSlider(Qt.Horizontal)
            s.setRange(lo, hi)
            s.setValue(int(self.s[key] * div))
            s.setFixedWidth(140)
            if div == 1:
                s.sliderReleased.connect(lambda k=key, w=s: self.set(k, w.value()))
            else:
                s.valueChanged.connect(lambda v, k=key, d=div: self.set(k, v / d))
            sl.addWidget(s)
            sl.addSpacing(10)
        sl.addStretch()
        dl.addLayout(sl)

        cols = QHBoxLayout()
        left = QVBoxLayout()
        lab = QLabel("In the dock")
        lab.setObjectName("section")
        left.addWidget(lab)
        self.dock_pins = QListWidget()
        self.dock_pins.setIconSize(QSize(28, 28))
        self.dock_pins.setStyleSheet("QListWidget::item { color: white; padding: 4px; border-radius: 8px; }")
        left.addWidget(self.dock_pins)
        pb = QHBoxLayout()
        for text, fn in [("▲", lambda: self.move_pin(-1)), ("▼", lambda: self.move_pin(1)),
                         ("Remove", self.remove_pin)]:
            b = QPushButton(text)
            b.clicked.connect(fn)
            pb.addWidget(b)
        pb.addStretch()
        left.addLayout(pb)
        cols.addLayout(left, 1)

        right = QVBoxLayout()
        lab2 = QLabel("Add apps")
        lab2.setObjectName("section")
        right.addWidget(lab2)
        self.app_search = QLineEdit(placeholderText="Search your apps…")
        self.app_search.setStyleSheet("QLineEdit { background: rgba(255,255,255,0.08); border: 1px solid "
                                      "rgba(255,255,255,0.14); border-radius: 8px; padding: 5px 10px; }")
        self.app_search.textChanged.connect(lambda _t: self.fill_apps())
        right.addWidget(self.app_search)
        self.app_list = QListWidget()
        self.app_list.setStyleSheet("QListWidget::item { color: white; padding: 3px; border-radius: 8px; }")
        self.app_list.itemDoubleClicked.connect(lambda _it: self.add_app())
        right.addWidget(self.app_list)
        ab = QHBoxLayout()
        add = QPushButton("＋ Add to dock")
        add.setObjectName("primary")
        add.clicked.connect(self.add_app)
        ab.addWidget(add)
        addf = QPushButton("Add file / folder…")
        addf.clicked.connect(self.add_file_pin)
        ab.addWidget(addf)
        ab.addStretch()
        right.addLayout(ab)
        cols.addLayout(right, 1)
        dl.addLayout(cols, 1)
        hint = QLabel("Click an app to open or focus it · click the active app again to minimise · right-click "
                      "for more · drag any file or folder onto the dock to pin it")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        dl.addWidget(hint)
        self._apps = None
        return dp

    def fill_dock(self):
        import dock
        self.dock_pins.clear()
        for it in self.s.get("dock_apps", []):
            li = QListWidgetItem(it["name"])
            img = dock.shell_icon(it["id"], 64)
            if img is not None:
                li.setIcon(QIcon(QPixmap.fromImage(img)))
            self.dock_pins.addItem(li)
        if self._apps is None:
            self._apps = []
            self.app_list.clear()
            self.app_list.addItem("Loading your apps…")

            def work():
                self._apps_ready = dock.start_apps()
            self._apps_ready = None
            threading.Thread(target=work, daemon=True).start()
            self._apps_poll = QTimer(self, interval=300)
            self._apps_poll.timeout.connect(self._apps_check)
            self._apps_poll.start()

    def _apps_check(self):
        if self._apps_ready is not None:
            self._apps_poll.stop()
            self._apps = self._apps_ready
            self.fill_apps()

    def fill_apps(self):
        if not self._apps:
            return
        q = self.app_search.text().strip().lower()
        self.app_list.clear()
        for a in self._apps:
            if q and q not in a["name"].lower():
                continue
            li = QListWidgetItem(a["name"])
            li.setData(Qt.UserRole, a["id"])
            self.app_list.addItem(li)

    def save_pins(self, pins, select=None):
        self.set("dock_apps", pins)
        self.fill_dock()
        if select is not None and 0 <= select < self.dock_pins.count():
            self.dock_pins.setCurrentRow(select)

    def move_pin(self, d):
        i = self.dock_pins.currentRow()
        pins = list(self.s.get("dock_apps", []))
        if 0 <= i < len(pins) and 0 <= i + d < len(pins):
            pins[i], pins[i + d] = pins[i + d], pins[i]
            self.save_pins(pins, i + d)

    def remove_pin(self):
        i = self.dock_pins.currentRow()
        pins = list(self.s.get("dock_apps", []))
        if 0 <= i < len(pins):
            pins.pop(i)
            self.save_pins(pins, min(i, len(pins) - 1))

    def add_app(self):
        it = self.app_list.currentItem()
        if not it or not it.data(Qt.UserRole):
            return
        pins = list(self.s.get("dock_apps", []))
        if it.data(Qt.UserRole) not in {p["id"] for p in pins}:
            pins.append({"id": it.data(Qt.UserRole), "name": it.text()})
            self.save_pins(pins, len(pins) - 1)

    def add_file_pin(self):
        path, _ = QFileDialog.getOpenFileName(self, "Pin a file or app", os.path.expanduser("~"))
        if path:
            path = os.path.normpath(path)
            pins = list(self.s.get("dock_apps", []))
            pins.append({"id": path, "name": os.path.splitext(os.path.basename(path))[0]})
            self.save_pins(pins, len(pins) - 1)

    # ================================================================ GENERAL
    # ================================================================ TASKBAR
    def build_taskbar(self):
        import taskbar
        tp = QWidget()
        form = QFormLayout(tp)
        form.setContentsMargins(8, 16, 8, 8)
        form.setVerticalSpacing(16)
        form.setLabelAlignment(Qt.AlignLeft)
        self.tb_hide = QCheckBox()
        self.tb_hide.setChecked(bool(self.s["tb_hide"]))
        self.tb_hide.toggled.connect(self.tb_hide_changed)
        form.addRow("Hide the Windows taskbar (the dock replaces it)", self.tb_hide)
        self.tb_auto = QCheckBox()
        self.tb_auto.toggled.connect(lambda v: (taskbar.set_autohide(v), self.fill_taskbar()))
        form.addRow("Auto-hide the taskbar (Windows setting)", self.tb_auto)
        self.tb_align = QComboBox()
        self.tb_align.addItems(["Centre", "Left"])
        self.tb_align.activated.connect(lambda i: taskbar.set_align("left" if i == 1 else "center"))
        form.addRow("Taskbar icons", self.tb_align)
        hint = QLabel("Hide: the taskbar comes back as soon as you turn this off or quit Pixel Notch; the Windows "
                      "key still opens Start." + chr(10) + "Transparent / blur taskbar: this Windows 11 build no longer lets "
                      "apps restyle the taskbar, so for the see-through glass look hide it and use the dock.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        form.addRow(hint)
        return tp

    def fill_taskbar(self):
        import taskbar
        for w, v in ((self.tb_auto, taskbar.get_autohide()),):
            w.blockSignals(True)
            w.setChecked(v)
            w.blockSignals(False)
        self.tb_auto.setEnabled(not self.s["tb_hide"])
        self.tb_align.setCurrentIndex(1 if taskbar.get_align() == "left" else 0)

    def tb_hide_changed(self, v):
        self.set("tb_hide", v)
        QTimer.singleShot(300, self.fill_taskbar)

    def build_general(self):
        gp = QWidget()
        form = QFormLayout(gp)
        form.setContentsMargins(8, 16, 8, 8)
        form.setVerticalSpacing(14)
        form.setLabelAlignment(Qt.AlignLeft)

        mode = QComboBox()
        mode.addItems(["Click to open", "Open on hover"])
        mode.setCurrentIndex(0 if self.s["open_mode"] == "click" else 1)
        mode.currentIndexChanged.connect(lambda i: self.set("open_mode", "click" if i == 0 else "hover"))
        form.addRow("Open panel", mode)
        form.addRow("Glass darkness", self.slider("glass", 0, 95))
        form.addRow("Theme picture strength", self.slider("art_opacity", 0, 100))
        blend = self.slider("art_blend", 0, 100)
        blend.sliderReleased.connect(self.blend_changed)
        form.addRow("Upload colour grade", blend)

        sp = QDoubleSpinBox()
        sp.setRange(2, 15)
        sp.setSingleStep(0.5)
        sp.setSuffix(" s")
        sp.setValue(self.s["note_secs"])
        sp.valueChanged.connect(lambda v: self.set("note_secs", v))
        form.addRow("Notification time", sp)
        cd = QDoubleSpinBox()
        cd.setRange(0.3, 5)
        cd.setSingleStep(0.1)
        cd.setSuffix(" s")
        cd.setValue(self.s["close_delay"])
        cd.valueChanged.connect(lambda v: self.set("close_delay", v))
        form.addRow("Auto-close after mouse leaves", cd)
        for key, label in [("notifications", "Show notification banners"),
                           ("song_pop", "Pop up when song changes"),
                           ("show_dock", "Show app row in the panel (Spotify / YouTube / WhatsApp)"),
                           ("play_video", "Play video themes"),
                           ("video_small", "Loop the theme video in the closed notch too"),
                           ("album_colors", "Colour music bars from album art"),
                           ("clock24", "24-hour clock")]:
            cb = QCheckBox()
            cb.setChecked(bool(self.s[key]))
            cb.toggled.connect(lambda v, k=key: self.set(k, v))
            form.addRow(label, cb)
        auto = QCheckBox()
        auto.setChecked(self.autostart_get())
        auto.toggled.connect(self.autostart_set)
        form.addRow("Start with Windows", auto)
        g_hint = QLabel("Gestures: drag the notch up to hide it · press the top edge and drag down "
                        "to bring it back · scroll on it to change volume · right-click for menu")
        g_hint.setObjectName("hint")
        g_hint.setWordWrap(True)
        form.addRow(g_hint)
        return gp

    def slider(self, key, lo, hi):
        sl = QSlider(Qt.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(int(self.s[key] * 100))
        sl.setFixedWidth(260)
        sl.valueChanged.connect(lambda v: self.set(key, v / 100))
        return sl

    # ================================================================ common
    def set(self, key, value):
        self.s[key] = value
        self.s.save()
        self.on_change()
        if key == "theme":
            self.restyle()

    def restyle(self):
        acc = self.theme()["accent"]
        if QColor(acc).lightness() > 225:
            acc = "#d0d0d8"
        self.setStyleSheet(STYLE.replace("ACCENT", acc))
        if not self._job or self._job["done"]:
            self.sel_label.setText("Theme: " + self.theme()["name"])
        self.update()

    def open(self):
        g = QGuiApplication.primaryScreen().availableGeometry()
        if not self.isVisible():
            self.move(g.x() + (g.width() - self.W) // 2, g.y() + (g.height() - self.H) // 2)
            self.blur = grab_blur(self.x(), self.y(), self.W, self.H)
        self.show()
        self.raise_()
        self.activateWindow()
        if self.stack.currentIndex() == 1:
            self.fill_wallpapers()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 22, 22)
        t = self.theme()
        paint_glass(p, path, r, self.blur, t["tint"], max(0.62, self.s["glass"]), t["accent"], t["accent2"])

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() < 60:
            self.drag = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self.drag is not None:
            self.move(e.globalPosition().toPoint() - self.drag)

    def mouseReleaseEvent(self, e):
        if self.drag is not None:
            self.drag = None
            self.setWindowOpacity(0)          # re-sample backdrop without capturing ourselves
            QApplication.processEvents()
            self.blur = grab_blur(self.x(), self.y(), self.W, self.H)
            self.setWindowOpacity(1)
            self.update()
