"""Video player for Pixel Notch (Qt Multimedia: picture + sound).

NotchPlayer : decodes a file, keeps the newest frame; the notch paints it inside its panel.
PopOut      : floating, always-on-top picture-in-picture window (drag to move, drag the corner to
              resize, double-click for fullscreen, Esc/✕ sends it back to the notch).
"""
import os
import time

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QCursor, QFont, QGuiApplication, QLinearGradient, QPainter, QPainterPath,
                           QPen)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import QWidget

VIDEO_EXT = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".ts")


def is_video(path):
    return os.path.splitext(path or "")[1].lower() in VIDEO_EXT


def fmt(ms):
    s = max(0, int(ms / 1000))
    h, m = divmod(s, 3600)
    m, s = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class NotchPlayer(QObject):
    changed = Signal()

    def __init__(self, volume=0.8):
        super().__init__()
        self.path = None
        self.pinned = False
        self.frame = None               # newest QVideoFrame
        self.serial = 0                 # bumps on every new frame
        self._img = (None, None, None)  # (serial, size, QImage)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(volume)
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self._frame)
        self.mp = QMediaPlayer(self)
        self.mp.setAudioOutput(self.audio)
        self.mp.setVideoSink(self.sink)
        self.mp.mediaStatusChanged.connect(lambda *_a: self.changed.emit())
        self.mp.errorOccurred.connect(lambda *_a: self.changed.emit())

    # ----- state -----
    @property
    def active(self):
        return self.path is not None

    @property
    def playing(self):
        return self.mp.playbackState() == QMediaPlayer.PlayingState

    @property
    def title(self):
        return os.path.splitext(os.path.basename(self.path))[0] if self.path else ""

    def error(self):
        return self.mp.errorString() if self.mp.error() != QMediaPlayer.NoError else ""

    def pos(self):
        return self.mp.position()

    def dur(self):
        return self.mp.duration()

    def volume(self):
        return self.audio.volume()

    # ----- control -----
    def open(self, path):
        self.path = path
        self.frame, self._img = None, (None, None, None)
        self.mp.setSource(QUrl.fromLocalFile(path))
        self.mp.play()
        self.changed.emit()

    def toggle(self):
        if self.playing:
            self.mp.pause()
        else:
            self.mp.play()
        self.changed.emit()

    def seek_frac(self, f):
        if self.dur() > 0:
            self.mp.setPosition(int(max(0.0, min(1.0, f)) * self.dur()))

    def skip(self, secs):
        self.mp.setPosition(max(0, min(self.dur(), self.pos() + int(secs * 1000))))

    def set_volume(self, v):
        self.audio.setVolume(max(0.0, min(1.0, v)))
        self.changed.emit()

    def close(self):
        self.mp.stop()
        self.mp.setSource(QUrl())
        self.path, self.frame, self._img = None, None, (None, None, None)
        self.pinned = False
        self.changed.emit()

    def _frame(self, f):
        if f.isValid():
            self.frame = f
            self.serial += 1

    # ----- picture -----
    def aspect(self):
        f = self.frame
        if f is None or f.width() <= 0 or f.height() <= 0:
            return 16 / 9
        return f.width() / f.height()

    def image(self, w, h, fill=False):
        """Newest frame scaled to fit (or fill) w x h device pixels, cached per frame."""
        if self.frame is None:
            return None
        key = (int(w), int(h), fill)
        if self._img[0] == self.serial and self._img[1] == key:
            return self._img[2]
        img = self.frame.toImage()
        if img.isNull():
            return self._img[2]
        img = img.scaled(key[0], key[1], Qt.KeepAspectRatioByExpanding if fill else Qt.KeepAspectRatio,
                         Qt.SmoothTransformation)
        self._img = (self.serial, key, img)
        return img


def paint_video(p, rect, player, radius, dpr, controls=1.0, hover=None, fill=False, pop=True):
    """Draw the current frame (letterboxed, or cropped with fill) and the overlay controls.
    Returns {button_name: QRectF} for hit-testing."""
    btn = {}
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.save()
    p.setClipPath(path)
    p.fillRect(rect, QColor(0, 0, 0))
    img = player.image(rect.width() * dpr, rect.height() * dpr, fill)
    if img is not None:
        iw, ih = img.width() / dpr, img.height() / dpr
        p.drawImage(QRectF(rect.center().x() - iw / 2, rect.center().y() - ih / 2, iw, ih), img)
    elif player.error():
        _txt(p, rect.adjusted(12, 0, -12, 0), "Can't play this video: " + player.error(), 12,
             QColor(255, 130, 130))
    else:
        _txt(p, rect, "Loading…", 13, QColor(255, 255, 255, 170))
    if controls > 0.02:
        p.setOpacity(p.opacity() * controls)
        btn = _controls(p, rect, player, hover, pop)
    p.restore()
    return btn


def _txt(p, rect, s, size, color, align=Qt.AlignCenter, bold=False):
    f = QFont("Segoe UI Variable Display")
    f.setPixelSize(size)
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    p.setFont(f)
    p.setPen(color)
    p.drawText(rect, align, p.fontMetrics().elidedText(s, Qt.ElideRight, int(rect.width())))


def _controls(p, r, player, hover, pop):
    btn = {}
    g = QLinearGradient(0, r.top(), 0, r.top() + 50)
    g.setColorAt(0, QColor(0, 0, 0, 150))
    g.setColorAt(1, QColor(0, 0, 0, 0))
    p.fillRect(QRectF(r.left(), r.top(), r.width(), 50), g)
    g = QLinearGradient(0, r.bottom() - 78, 0, r.bottom())
    g.setColorAt(0, QColor(0, 0, 0, 0))
    g.setColorAt(1, QColor(0, 0, 0, 200))
    p.fillRect(QRectF(r.left(), r.bottom() - 78, r.width(), 78), g)

    pad = 18
    tops = [("v_close", "✕", "Close video"), ("v_pop", "⧉", "Pop out"),
            ("v_theme", "✦", "Make a notch theme from this video"), ("v_pin", "📌", "Keep open")]
    if not pop:
        tops = [t for t in tops if t[0] not in ("v_pop", "v_pin")]
    x = r.right() - pad
    for name, icon, _tip in tops:
        b = QRectF(x - 26, r.top() + 10, 26, 26)
        _icon_btn(p, b, icon, hover, 12 if name == "v_pin" else 14, on=name == "v_pin" and player.pinned)
        btn[name] = b
        x -= 32
    _txt(p, QRectF(r.left() + pad, r.top() + 10, x - r.left() - pad - 6, 26), player.title, 13,
         QColor(255, 255, 255), Qt.AlignLeft | Qt.AlignVCenter, True)

    by = r.bottom() - 44
    bar = QRectF(r.left() + pad, by, r.width() - 2 * pad, 4)
    hot = hover is not None and bar.adjusted(0, -8, 0, 8).contains(hover)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 60))
    p.drawRoundedRect(bar, 2, 2)
    frac = player.pos() / player.dur() if player.dur() > 0 else 0
    p.setBrush(QColor(255, 255, 255))
    p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(4, bar.width() * frac), bar.height()), 2, 2)
    if hot:
        p.drawEllipse(QPointF(bar.left() + bar.width() * frac, bar.center().y()), 6, 6)
    btn["v_seek"] = bar.adjusted(0, -8, 0, 8)

    cy = r.bottom() - 20
    x = r.left() + pad - 6
    for name, icon in [("v_back", "↺"), ("v_play", "⏸" if player.playing else "▶"), ("v_fwd", "↻")]:
        b = QRectF(x, cy - 14, 28, 28)
        _icon_btn(p, b, icon, hover, 17 if name == "v_play" else 15)
        btn[name] = b
        x += 32
    _txt(p, QRectF(x + 6, cy - 10, 150, 20), f"{fmt(player.pos())} / {fmt(player.dur())}", 11,
         QColor(255, 255, 255, 210), Qt.AlignLeft | Qt.AlignVCenter)
    vw = 70
    vb = QRectF(r.right() - pad - vw, cy - 2, vw, 4)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 60))
    p.drawRoundedRect(vb, 2, 2)
    p.setBrush(QColor(255, 255, 255))
    p.drawRoundedRect(QRectF(vb.left(), vb.top(), vb.width() * player.volume(), 4), 2, 2)
    btn["v_vol"] = vb.adjusted(0, -9, 0, 9)
    _txt(p, QRectF(vb.left() - 28, cy - 10, 24, 20), "🔊" if player.volume() > 0.01 else "🔇", 12,
         QColor(255, 255, 255, 210))
    return btn


def _icon_btn(p, b, icon, hover, size, on=False):
    if on or (hover is not None and b.contains(hover)):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 70 if on else 40))
        p.drawEllipse(b)
    f = QFont("Segoe UI Symbol")
    f.setPixelSize(size)
    p.setFont(f)
    p.setPen(QColor(255, 255, 255))
    p.drawText(b, Qt.AlignCenter, icon)


def act(player, name, pos, rect):
    """Shared button handling. Returns True when handled here."""
    if name == "v_play":
        player.toggle()
    elif name == "v_back":
        player.skip(-10)
    elif name == "v_fwd":
        player.skip(10)
    elif name == "v_seek":
        player.seek_frac((pos.x() - rect.left()) / max(1.0, rect.width()))
    elif name == "v_vol":
        player.set_volume((pos.x() - rect.left()) / max(1.0, rect.width()))
    else:
        return False
    return True


class PopOut(QWidget):
    """Picture-in-picture window. Emits back() when it returns the video to the notch."""
    back = Signal()
    make_theme = Signal()

    def __init__(self, player):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Pixel Notch Video")
        self.setMouseTracking(True)
        self.player = player
        self.btn = {}
        self.drag = None
        self.drag_start = None
        self.resize_from = None
        self.last_move = time.time()
        self.timer = QTimer(self, interval=16, timeout=self.update)

    def open(self):
        g = QGuiApplication.primaryScreen().availableGeometry()
        w = min(560, int(g.height() * 0.62 * self.player.aspect()))
        self.resize(w, int(w / self.player.aspect()))
        self.move(g.right() - self.width() - 28, g.bottom() - self.height() - 28)
        self.show()
        self.raise_()
        self.timer.start()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        hover = QPointF(self.mapFromGlobal(QCursor.pos()))
        inside = self.rect().contains(hover.toPoint())
        show = 1.0 if not self.player.playing or (inside and time.time() - self.last_move < 2.5) else 0.0
        rad = 0 if self.isFullScreen() else 16
        self.btn = paint_video(p, r, self.player, rad, self.devicePixelRatioF(), show,
                               hover if inside else None, pop=False)
        if not self.isFullScreen():
            p.setPen(QPen(QColor(255, 255, 255, 45), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, 16, 16)
        if not self.player.active:
            self.close_pop()

    def close_pop(self):
        self.timer.stop()
        if self.isFullScreen():
            self.showNormal()
        self.hide()

    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() != Qt.LeftButton:
            return
        if not self.isFullScreen() and pos.x() > self.width() - 20 and pos.y() > self.height() - 20:
            self.resize_from = (e.globalPosition(), self.size())
            return
        for name, b in self.btn.items():
            if b.contains(pos):
                if act(self.player, name, pos, b):
                    return
                if name == "v_close":
                    self.close_pop()
                    self.back.emit()
                elif name == "v_theme":
                    self.make_theme.emit()
                return
        self.drag = e.globalPosition().toPoint() - self.pos()
        self.drag_start = e.globalPosition()

    def mouseMoveEvent(self, e):
        self.last_move = time.time()
        if self.resize_from:
            g0, s0 = self.resize_from
            w = max(260, s0.width() + int(e.globalPosition().x() - g0.x()))
            self.resize(w, int(w / self.player.aspect()))
        elif self.drag is not None and not self.isFullScreen():
            self.move(e.globalPosition().toPoint() - self.drag)
        edge = e.position().x() > self.width() - 20 and e.position().y() > self.height() - 20
        self.setCursor(Qt.SizeFDiagCursor if edge or self.resize_from else Qt.ArrowCursor)

    def mouseReleaseEvent(self, e):
        if self.drag is not None and (e.globalPosition() - self.drag_start).manhattanLength() < 4:
            self.player.toggle()          # plain click on the picture = play / pause
        self.drag = None
        self.resize_from = None

    def mouseDoubleClickEvent(self, _e):
        self.player.toggle()              # undo the single-click toggle
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def wheelEvent(self, e):
        self.player.set_volume(self.player.volume() + (0.05 if e.angleDelta().y() > 0 else -0.05))

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Space:
            self.player.toggle()
        elif k == Qt.Key_Left:
            self.player.skip(-5)
        elif k == Qt.Key_Right:
            self.player.skip(5)
        elif k == Qt.Key_Escape:
            if self.isFullScreen():
                self.showNormal()
            else:
                self.close_pop()
                self.back.emit()
