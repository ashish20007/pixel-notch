"""Music wallpaper: the desktop follows the song that is playing.

Called by wallpaper.DeskView.paintEvent when the wallpaper setting is "music:<style>".
Background = the track's cover art, blurred and darkened; big clock; synced lyrics
(from lyrics.py) drawn in one of three styles:

  flow           Apple-Music style: flowing cover colours, cover card, smooth scrolling lyrics
  karaoke        one huge line that fills with colour as it is sung
  vinyl          spinning record of the cover + scrolling lyrics
  cinema         movie subtitles over the cover, letterbox bars
  neon           glowing neon line that fades in, over a slowly moving grid
  poster         magazine layout: cover on the left, huge uppercase line
  glass          frosted glass card with previous / current / next line
  captions       reel-style captions, the sung word in a colour box
  typewriter     letters type out with a blinking cursor
  wave           words float on a slow wave
  outline        huge hollow letters that fill as they are sung
  vhs            retro tape: RGB split, scanlines, tracking glitch
  elegant        italic serif, slow cross-fades
  constellation  words of the current line scattered as stars joined by thin lines
  bold           huge heavy words that pop in one by one
  minimal        clock, current line, next line dimmed

No data files of its own (lyrics.py caches lyrics).
"""
import io
import math
import random
import time

from PIL import Image, ImageEnhance, ImageFilter
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient)

import lyrics

STYLES = {"flow": "Live Lyrics · Flow",
          "karaoke": "Live Lyrics · Karaoke",
          "vinyl": "Live Lyrics · Vinyl",
          "cinema": "Live Lyrics · Cinema",
          "neon": "Live Lyrics · Neon",
          "poster": "Live Lyrics · Poster",
          "glass": "Live Lyrics · Glass",
          "captions": "Live Lyrics · Captions",
          "typewriter": "Live Lyrics · Typewriter",
          "wave": "Live Lyrics · Wave",
          "outline": "Live Lyrics · Outline",
          "vhs": "Live Lyrics · VHS",
          "elegant": "Live Lyrics · Elegant",
          "constellation": "Live Lyrics · Constellation",
          "bold": "Live Lyrics · Big Words",
          "minimal": "Live Lyrics · Minimal"}
# user options (settings → Lyrics); WallpaperManager copies them from the settings every frame
OPT = {"size": 1.0, "color": "", "bright": 1.0, "clock": True, "offset": 0.0}
SANS = "Segoe UI Variable Display"
SERIF = "Georgia"


def _qimage(im):
    im = im.convert("RGB")
    data = im.tobytes()
    q = QImage(data, im.width, im.height, im.width * 3, QImage.Format_RGB888)
    return q.copy()


def _accent(im):
    small = im.convert("RGB").resize((40, 40))
    best, score = (255, 80, 120), -1
    for r, g, b in small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata():
        mx, mn = max(r, g, b), min(r, g, b)
        s = (mx - mn) * (mx / 255)
        if s > score:
            best, score = (r, g, b), s
    c = QColor(*best)
    h, s, v, _ = c.getHsv()
    return QColor.fromHsv(max(h, 0), max(s, 140), max(v, 220))


class MusicState:
    def __init__(self):
        self.lyr = lyrics.Lyrics()
        self.art_key = None
        self.bg = None            # blurred cover (QImage)
        self.cover = None         # sharp cover (QImage)
        self.accent = QColor("#ff4f8b")
        self.auto_accent = QColor("#ff4f8b")
        self.opt_key = None
        self.media = {}
        self.pos = 0.0
        self.line_i = -1
        self.line_t = time.perf_counter()
        self.mesh = None          # tiny, very blurred, saturated cover for the flowing background
        self.scroll = 0.0         # Flow: animated lyric scroll position (line index, float)
        self.layout = {}          # Flow: (W, i) -> wrapped height of line i
        self.lines_img = {}       # (style, W, i) -> pre-rendered white text of lyric line i
        self.bgbuf = None         # quarter-res background, scaled up (it is blurry anyway)
        self.bg_n = 0
        self.spin = 0.0           # Vinyl: record angle
        self.disc = None          # Vinyl: pre-rendered record (grooves)
        self.last_t = time.perf_counter()

    def update(self, media, pos):
        self.media = media or {}
        self.pos = pos + OPT["offset"]
        m = self.media
        if m.get("title"):
            self.lyr.want(m.get("artist", ""), m["title"], m.get("dur", 0))
        art = m.get("art")
        key = (m.get("title"), len(art) if art else 0)
        if key != self.art_key:
            self.art_key = key
            self.bg = self.cover = self.mesh = None
            self.layout = {}
            self.lines_img = {}
            self.disc = None
            if art:
                try:
                    im = Image.open(io.BytesIO(art)).convert("RGB")
                    w = 640
                    big = im.resize((w, int(w * im.height / im.width)), Image.LANCZOS)
                    blur = big.filter(ImageFilter.GaussianBlur(28))
                    blur = ImageEnhance.Brightness(ImageEnhance.Color(blur).enhance(1.35)).enhance(0.55)
                    self.bg = _qimage(blur)
                    sq = im.resize((96, 96), Image.LANCZOS).filter(ImageFilter.GaussianBlur(14))
                    sq = ImageEnhance.Color(sq).enhance(2.1)
                    self.mesh = _qimage(ImageEnhance.Brightness(sq).enhance(1.0))
                    self.cover = _qimage(im)
                    self.accent = self.auto_accent = _accent(im)
                except Exception:
                    pass


# ---------------------------------------------------------------- drawing helpers
def _font(fam, px, weight=QFont.Normal, italic=False):
    px = px * OPT["size"]
    f = QFont(fam)
    f.setPixelSize(max(1, int(px)))
    f.setWeight(weight)
    f.setItalic(italic)
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def _glow_text(p, rect, flags, text, font, color, glow, radius=6):
    p.setFont(font)
    g = QColor(glow)
    for i in range(radius, 0, -2):
        g.setAlpha(int(18 * (1 - i / (radius + 1))) + 4)
        p.setPen(g)
        for dx, dy in ((i, 0), (-i, 0), (0, i), (0, -i)):
            p.drawText(rect.translated(dx, dy), flags, text)
    p.setPen(color)
    p.drawText(rect, flags, text)


def _background(p, W, H, st, now):
    if st.bg is not None:
        s = max(W / st.bg.width(), H / st.bg.height()) * (1.12 + 0.03 * math.sin(now * 0.08))
        dw, dh = st.bg.width() * s, st.bg.height() * s
        ox = (W - dw) / 2 + (dw - W) * 0.15 * math.sin(now * 0.05)
        oy = (H - dh) / 2 + (dh - H) * 0.15 * math.cos(now * 0.04)
        p.drawImage(QRectF(ox, oy, dw, dh), st.bg)
    else:
        g = QLinearGradient(0, 0, W, H)
        g.setColorAt(0, QColor(18, 14, 30))
        g.setColorAt(1, QColor(4, 4, 8))
        p.fillRect(QRectF(0, 0, W, H), g)
    rg = QRadialGradient(QPointF(W / 2, H * 0.45), max(W, H) * 0.75)
    rg.setColorAt(0, QColor(0, 0, 0, 0))
    rg.setColorAt(1, QColor(0, 0, 0, 170))
    p.fillRect(QRectF(0, 0, W, H), rg)


def _clock(p, W, H, top, size, clock24):
    if not OPT["clock"]:
        return
    t = time.localtime()
    hh = time.strftime("%H:%M" if clock24 else "%I:%M", t).lstrip("0") if not clock24 else time.strftime("%H:%M", t)
    if not OPT["clock"]:
        hh = ""
    if not clock24 and hh.startswith(":"):
        hh = "12" + hh
    date = time.strftime("%a %d %b", t)
    p.setFont(_font(SANS, size * 0.16, QFont.DemiBold))
    p.setPen(QColor(255, 255, 255, 200))
    p.drawText(QRectF(0, top, W, size * 0.25), Qt.AlignHCenter | Qt.AlignTop, date)
    _glow_text(p, QRectF(0, top + size * 0.18, W, size * 1.1), Qt.AlignHCenter | Qt.AlignTop, hh,
               _font(SERIF, size, QFont.Normal, True), QColor(255, 255, 255, 235), QColor(255, 255, 255), 8)


def _now_playing(p, W, H, st, scale):
    m = st.media
    if not m.get("title"):
        return
    pad = 34 * scale
    sz = 54 * scale
    x, y = pad, H - pad - sz
    if st.cover is not None:
        path = QPainterPath()
        path.addRoundedRect(QRectF(x, y, sz, sz), 10 * scale, 10 * scale)
        p.save()
        p.setClipPath(path)
        p.drawImage(QRectF(x, y, sz, sz), st.cover)
        p.restore()
        x += sz + 14 * scale
    p.setFont(_font(SANS, 17 * scale, QFont.DemiBold))
    p.setPen(QColor(255, 255, 255, 235))
    p.drawText(QRectF(x, y + 4 * scale, W * 0.4, sz / 2), Qt.AlignLeft | Qt.AlignVCenter, m["title"])
    p.setFont(_font(SANS, 14 * scale))
    p.setPen(QColor(255, 255, 255, 160))
    p.drawText(QRectF(x, y + sz / 2, W * 0.4, sz / 2), Qt.AlignLeft | Qt.AlignVCenter, m.get("artist", ""))
    if m.get("dur"):
        bw = 180 * scale
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 50))
        p.drawRoundedRect(QRectF(x, y + sz + 6 * scale, bw, 3 * scale), 1.5 * scale, 1.5 * scale)
        p.setBrush(st.accent)
        p.drawRoundedRect(QRectF(x, y + sz + 6 * scale, bw * min(1, st.pos / m["dur"]), 3 * scale),
                          1.5 * scale, 1.5 * scale)


def _ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


# ---------------------------------------------------------------- styles
def _constellation(p, W, H, st, line_i, line, prog, age, scale):
    words = [w for w in line.split() if w.strip()]
    if not words:
        return
    rnd = random.Random(line_i * 7919 + len(line))
    cx, cy = W / 2, H * 0.56
    rx, ry = W * 0.24, H * 0.13
    key = max(range(len(words)), key=lambda k: len(words[k].strip(",.!?'\"")))
    pts = []
    for k in range(len(words)):
        a = (k / max(1, len(words))) * math.pi * 2 + rnd.uniform(-0.5, 0.5)
        r = rnd.uniform(0.35, 1.0)
        pts.append(QPointF(cx + math.cos(a) * rx * r + rnd.uniform(-30, 30) * scale,
                           cy + math.sin(a) * ry * r * 1.4))
    pts.sort(key=lambda q: q.x())
    shown = len(words) * min(1.0, 0.25 + prog * 1.4)
    p.setPen(QPen(QColor(255, 255, 255, 120), 1.1 * scale))
    for k in range(len(pts) - 1):
        f = max(0.0, min(1.0, shown - k - 1))
        if f <= 0:
            break
        a, b = pts[k], pts[k + 1]
        p.drawLine(a, QPointF(a.x() + (b.x() - a.x()) * f, a.y() + (b.y() - a.y()) * f))
    for k in range(0, len(pts) - 2, 3):            # a few cross links, like a star map
        if shown > k + 2:
            p.setPen(QPen(QColor(255, 255, 255, 50), 1 * scale))
            p.drawLine(pts[k], pts[k + 2])
    for k, (w, q) in enumerate(zip(words, pts)):
        f = _ease((shown - k) * 1.5)
        if f <= 0:
            continue
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, int(230 * f)))
        p.drawEllipse(q, 3.2 * scale, 3.2 * scale)
        if k == key:
            fnt = _font(SANS, 46 * scale * (0.85 + 0.15 * f), QFont.Black)
            col = QColor(255, 255, 255, int(255 * f))
            rect = QRectF(q.x() - 400 * scale, q.y() + 8 * scale, 800 * scale, 70 * scale)
            _glow_text(p, rect, Qt.AlignHCenter | Qt.AlignTop, w, fnt, col, st.accent, 10)
        else:
            p.setFont(_font(SANS, 15 * scale, QFont.DemiBold))
            p.setPen(QColor(255, 255, 255, int(215 * f)))
            p.drawText(QRectF(q.x() - 200 * scale, q.y() + 8 * scale, 400 * scale, 26 * scale),
                       Qt.AlignHCenter | Qt.AlignTop, w)
        p.setPen(QPen(QColor(255, 255, 255, int(90 * f)), 1 * scale))
        s = 6 * scale
        p.drawLine(QPointF(q.x() - s, q.y()), QPointF(q.x() + s, q.y()))


def _bold(p, W, H, st, line_i, line, prog, age, scale):
    words = [w for w in line.split() if w.strip()]
    if not words:
        return
    shown = len(words) * min(1.0, 0.2 + prog * 1.6)
    rows, row, width = [], [], 0
    fm = QFontMetricsF(_font(SANS, 120 * scale, QFont.Black))
    for w in words:
        ww = fm.horizontalAdvance(w.upper() + " ")
        if row and width + ww > W * 0.78:
            rows.append(row)
            row, width = [], 0
        row.append(w)
        width += ww
    if row:
        rows.append(row)
    rows = rows[-3:]
    big = 120 * scale if len(rows) <= 2 else 96 * scale
    lh = big * 0.95
    y = H * 0.56 - lh * len(rows) / 2
    k = 0
    for r in rows:
        fnt = _font(SANS, big, QFont.Black)
        fmr = QFontMetricsF(fnt)
        total = sum(fmr.horizontalAdvance(w.upper() + " ") for w in r)
        x = (W - total) / 2
        for w in r:
            f = _ease((shown - k) * 1.3)
            k += 1
            txt = w.upper()
            adv = fmr.horizontalAdvance(txt + " ")
            if f > 0:
                p.save()
                p.translate(x + adv / 2, y + lh / 2)
                s = 0.7 + 0.3 * f
                p.scale(s, s)
                col = QColor(st.accent) if (k % 4 == 0) else QColor(255, 255, 255)
                col.setAlpha(int(255 * f))
                _glow_text(p, QRectF(-adv / 2, -lh / 2, adv, lh), Qt.AlignCenter, txt, fnt, col,
                           st.accent, 12)
                p.restore()
            x += adv
        y += lh


def _minimal(p, W, H, st, line_i, line, prog, age, scale):
    f = _ease(age * 2.5)
    p.setFont(_font(SANS, 44 * scale, QFont.DemiBold))
    c = QColor(255, 255, 255, int(245 * f))
    _glow_text(p, QRectF(W * 0.1, H * 0.5 + (1 - f) * 20 * scale, W * 0.8, 120 * scale),
               Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, line, p.font(), c, st.accent, 8)
    nxt = st.lyr.lines[line_i + 1][1] if 0 <= line_i + 1 < len(st.lyr.lines) else ""
    if nxt:
        p.setFont(_font(SANS, 24 * scale))
        p.setPen(QColor(255, 255, 255, 90))
        p.drawText(QRectF(W * 0.1, H * 0.5 + 130 * scale, W * 0.8, 80 * scale),
                   Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, nxt)


# ---------------------------------------------------------------- Flow (default): Apple-Music-style lyrics
def _hue_of(text):
    h = 0
    for ch in text or "pixel":
        h = (h * 31 + ord(ch)) % 360
    return h


def _flow_bg_draw(p, W, H, st, now):
    p.fillRect(QRectF(0, 0, W, H), QColor(8, 8, 12))
    if st.mesh is not None:
        # three huge, slowly turning copies of the blurred cover = a living colour mesh
        D = max(W, H) * 1.6
        for k, (sp, al, ox, oy) in enumerate(((0.020, 1.0, -0.15, -0.20), (-0.016, 0.55, 0.25, 0.15),
                                              (0.012, 0.45, -0.05, 0.35))):
            p.save()
            p.setOpacity(al)
            p.translate(W * (0.5 + ox) + math.sin(now * 0.05 + k) * W * 0.06,
                        H * (0.5 + oy) + math.cos(now * 0.04 + k * 2) * H * 0.06)
            p.rotate(math.degrees(now * sp) + k * 120)
            p.drawImage(QRectF(-D / 2, -D / 2, D, D), st.mesh)
            p.restore()
        p.setOpacity(1.0)
    else:
        base = _hue_of(st.media.get("title"))
        for k in range(3):
            c = QColor.fromHsv((base + k * 40) % 360, 200, 150)
            x = W * (0.3 + 0.4 * math.sin(now * 0.04 + k * 2.1))
            y = H * (0.4 + 0.3 * math.cos(now * 0.035 + k * 1.7))
            g = QRadialGradient(QPointF(x, y), max(W, H) * 0.55)
            g.setColorAt(0, c)
            c2 = QColor(c)
            c2.setAlpha(0)
            g.setColorAt(1, c2)
            p.fillRect(QRectF(0, 0, W, H), g)
    b = OPT["bright"]
    if b <= 1:
        p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, int(80 + (1 - b) * 170)))   # keep text readable
    else:
        p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, int(80 * (2 - b))))
        p.fillRect(QRectF(0, 0, W, H), QColor(255, 255, 255, int((b - 1) * 40)))
    v = QLinearGradient(0, 0, 0, H)
    v.setColorAt(0, QColor(0, 0, 0, 70))
    v.setColorAt(0.5, QColor(0, 0, 0, 0))
    v.setColorAt(1, QColor(0, 0, 0, 110))
    p.fillRect(QRectF(0, 0, W, H), v)


def _flow_background(p, W, H, st, now):
    bw, bh = max(64, W // 4), max(36, H // 4)
    st.bg_n += 1
    if st.bgbuf is None or st.bgbuf.size() != QSize(bw, bh) or st.bg_n % 2 == 0:
        img = QImage(bw, bh, QImage.Format_RGB32)
        q = QPainter(img)
        q.setRenderHint(QPainter.SmoothPixmapTransform)
        _flow_bg_draw(q, bw, bh, st, now)
        q.end()
        st.bgbuf = img
    p.drawImage(QRectF(0, 0, W, H), st.bgbuf)


def _line_img(st, tag, W, k, text, font, w, color=QColor(255, 255, 255), align=Qt.AlignLeft):
    """White text of one lyric line, wrapped to width w, rendered once and cached."""
    key = (tag, int(W), k)
    img = st.lines_img.get(key)
    if img is None:
        flags = align | Qt.AlignTop | Qt.TextWordWrap
        fm = QFontMetricsF(font)
        r = fm.boundingRect(QRectF(0, 0, w, 10000), flags, text)
        img = QImage(int(w) + 4, int(r.height()) + 8, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        q = QPainter(img)
        q.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        q.setFont(font)
        q.setPen(color)
        q.drawText(QRectF(0, 0, w, r.height() + 8), flags, text)
        q.end()
        st.lines_img[key] = img
    return img


def _fmt(sec):
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def _flow_card(p, W, H, st, scale):
    m = st.media
    sz = 360 * scale
    x, y = W * 0.09, H * 0.5 - sz / 2 - 40 * scale
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y, sz, sz), 22 * scale, 22 * scale)
    for i in range(10, 0, -1):                                     # soft shadow
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 9))
        p.drawRoundedRect(QRectF(x - i * 2.2 * scale, y - i * 1.2 * scale + 14 * scale,
                                 sz + i * 4.4 * scale, sz + i * 4.4 * scale), 30 * scale, 30 * scale)
    if st.cover is not None:
        p.save()
        p.setClipPath(path)
        p.drawImage(QRectF(x, y, sz, sz), st.cover)
        p.restore()
    else:
        g = QLinearGradient(x, y, x + sz, y + sz)
        hb = _hue_of(m.get("title"))
        g.setColorAt(0, QColor.fromHsv(hb, 170, 230))
        g.setColorAt(1, QColor.fromHsv((hb + 50) % 360, 200, 120))
        p.setBrush(g)
        p.drawPath(path)
        p.setFont(_font(SANS, 120 * scale, QFont.Black))
        p.setPen(QColor(255, 255, 255, 200))
        p.drawText(QRectF(x, y, sz, sz), Qt.AlignCenter, "\u266a")
    ty = y + sz + 30 * scale
    p.setFont(_font(SANS, 30 * scale, QFont.Bold))
    p.setPen(QColor(255, 255, 255, 245))
    fm = QFontMetricsF(p.font())
    p.drawText(QRectF(x, ty, sz, 40 * scale), Qt.AlignLeft | Qt.AlignVCenter,
               fm.elidedText(lyrics.clean_title(m.get("title", "")), Qt.ElideRight, sz))
    p.setFont(_font(SANS, 21 * scale))
    p.setPen(QColor(255, 255, 255, 165))
    fm = QFontMetricsF(p.font())
    p.drawText(QRectF(x, ty + 40 * scale, sz, 32 * scale), Qt.AlignLeft | Qt.AlignVCenter,
               fm.elidedText(m.get("artist", ""), Qt.ElideRight, sz))
    if m.get("dur"):
        by = ty + 92 * scale
        f = min(1.0, st.pos / m["dur"])
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 60))
        p.drawRoundedRect(QRectF(x, by, sz, 5 * scale), 2.5 * scale, 2.5 * scale)
        p.setBrush(QColor(255, 255, 255, 230))
        p.drawRoundedRect(QRectF(x, by, sz * f, 5 * scale), 2.5 * scale, 2.5 * scale)
        p.setFont(_font(SANS, 15 * scale, QFont.DemiBold))
        p.setPen(QColor(255, 255, 255, 140))
        p.drawText(QRectF(x, by + 10 * scale, sz, 22 * scale), Qt.AlignLeft, _fmt(st.pos))
        p.drawText(QRectF(x, by + 10 * scale, sz, 22 * scale), Qt.AlignRight, "-" + _fmt(m["dur"] - st.pos))


def _flow_clock(p, W, H, scale, clock24):
    if not OPT["clock"]:
        return
    t = time.localtime()
    hh = time.strftime("%H:%M" if clock24 else "%I:%M", t)
    if not OPT["clock"]:
        hh = ""
    if not clock24:
        hh = hh.lstrip("0") or "12"
    p.setFont(_font(SANS, 64 * scale, QFont.Bold))
    p.setPen(QColor(255, 255, 255, 235))
    p.drawText(QRectF(W * 0.09, H * 0.07, W * 0.4, 80 * scale), Qt.AlignLeft | Qt.AlignVCenter, hh)
    p.setFont(_font(SANS, 20 * scale, QFont.DemiBold))
    p.setPen(QColor(255, 255, 255, 150))
    p.drawText(QRectF(W * 0.09, H * 0.07 + 78 * scale, W * 0.4, 30 * scale), Qt.AlignLeft,
               time.strftime("%A, %d %B", t))


def _flow_lyrics(p, W, H, st, scale, now):
    lines = st.lyr.lines
    x, w = W * 0.45, W * 0.47
    big = _font(SANS, 54 * scale, QFont.Bold)
    i = st.lyr.at(st.pos)[0] if st.lyr.synced else -1
    if i != st.line_i:
        st.line_i, st.line_t = i, now
    target = max(0, i) if st.lyr.synced else 0
    if abs(target - st.scroll) > 3:                               # seek / new song: jump, don't scroll
        st.scroll = float(target)
    st.scroll += (target - st.scroll) * 0.09                      # eased scroll (runs at 60 fps)
    if abs(target - st.scroll) < 0.002:
        st.scroll = float(target)
    gap = 30 * scale

    def img(k):
        return _line_img(st, "flow", W, k, lines[k][1] or "♪", big, w)

    base = min(int(st.scroll), len(lines) - 1)
    frac = st.scroll - base
    anchor = H * 0.42
    y = anchor - (img(base).height() + gap) * frac
    yy, k = y, base - 1
    while k >= 0 and yy > -200 * scale:
        yy -= img(k).height() + gap
        _flow_line(p, x, yy, img(k), k, i, H, st.scroll)
        k -= 1
    yy, k = y, base
    while k < len(lines) and yy < H + 50 * scale:
        _flow_line(p, x, yy, img(k), k, i, H, st.scroll)
        yy += img(k).height() + gap
        k += 1
    p.setOpacity(1.0)


def _flow_line(p, x, y, im, k, active, H, scroll):
    if active >= 0:
        d = abs(k - scroll)                                       # smooth: brightness follows the scroll
        a = max(0.16, 1.0 - d * 0.62) if d < 1 else max(0.14, 0.38 - (d - 1) * 0.08)
    else:
        a = 0.7
    edge = min(1.0, max(0.0, min(y / (H * 0.14), (H - y) / (H * 0.22))))   # fade at top/bottom
    p.setOpacity(a * edge)
    p.drawImage(QPointF(x, y), im)


def _flow(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    _flow_background(p, W, H, st, now)
    m = st.media
    if not m.get("title"):
        _flow_clock(p, W, H, scale, clock24)
        p.setFont(_font(SANS, 24 * scale, QFont.DemiBold))
        p.setPen(QColor(255, 255, 255, 150))
        p.drawText(QRectF(0, H * 0.5, W, 40 * scale), Qt.AlignHCenter, "Play a song on Spotify or YouTube")
        return
    _flow_clock(p, W, H, scale, clock24)
    _flow_card(p, W, H, st, scale)
    if st.lyr.lines:
        _flow_lyrics(p, W, H, st, scale, now)
    else:
        p.setFont(_font(SANS, 40 * scale, QFont.Bold))
        p.setPen(QColor(255, 255, 255, 120))
        p.drawText(QRectF(W * 0.45, H * 0.42, W * 0.47, 200 * scale), Qt.AlignLeft | Qt.TextWordWrap,
                   "Finding lyrics\u2026" if st.lyr.loading else "No lyrics for this song")


# ---------------------------------------------------------------- Karaoke: one big line that fills as it is sung
def _karaoke(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    _flow_background(p, W, H, st, now)
    m = st.media
    t = time.localtime()
    hh = time.strftime("%H:%M" if clock24 else "%I:%M", t)
    if not OPT["clock"]:
        hh = ""
    p.setFont(_font(SANS, 22 * scale, QFont.DemiBold))
    p.setPen(QColor(255, 255, 255, 170))
    p.drawText(QRectF(0, H * 0.05, W, 34 * scale), Qt.AlignHCenter,
               (hh if clock24 else hh.lstrip("0")) + "   \u00b7   " + time.strftime("%a %d %b", t))
    _mini_now(p, W, H, st, scale)
    lines = st.lyr.lines
    if not m.get("title") or not lines or not st.lyr.synced:
        msg = "Play a song on Spotify or YouTube" if not m.get("title") else (
            "Finding lyrics\u2026" if st.lyr.loading else lyrics.clean_title(m["title"]))
        p.setFont(_font(SANS, 56 * scale, QFont.Black))
        p.setPen(QColor(255, 255, 255, 220))
        p.drawText(QRectF(W * 0.1, H * 0.42, W * 0.8, 200 * scale), Qt.AlignHCenter | Qt.TextWordWrap, msg)
        return
    i, _l, prog = st.lyr.at(st.pos)
    if i != st.line_i:
        st.line_i, st.line_t = i, now
    age = now - st.line_t
    w = W * 0.76
    x = (W - w) / 2
    big = _font(SANS, 76 * scale, QFont.Black)
    small = _font(SANS, 34 * scale, QFont.DemiBold)
    cy = H * 0.47
    if i >= 1:
        pi = _line_img(st, "ks", W, i - 1, lines[i - 1][1] or "\u266a", small, w, align=Qt.AlignHCenter)
        p.setOpacity(0.35)
        p.drawImage(QPointF(x, cy - 70 * scale - pi.height()), pi)
    if i >= 0:
        im = _line_img(st, "kb", W, i, lines[i][1] or "\u266a", big, w, align=Qt.AlignHCenter)
        f = _ease(age * 3.0)
        p.save()
        p.translate(W / 2, cy + im.height() / 2)
        sc = 0.92 + 0.08 * f
        p.scale(sc, sc)
        p.translate(-W / 2, -(cy + im.height() / 2))
        y = cy + (1 - f) * 24 * scale
        p.setOpacity(0.32 * f)
        p.drawImage(QPointF(x, y), im)
        # fill row by row, left to right, as the line is sung
        rowh = QFontMetricsF(big).lineSpacing()
        rows = max(1, round((im.height() - 8) / rowh))
        done = prog * 1.15 * rows                                  # finish a bit before the next line
        p.setOpacity(f)
        for r in range(rows):
            fr = max(0.0, min(1.0, done - r))
            if fr <= 0:
                break
            p.drawImage(QRectF(x, y + r * rowh, w * fr, rowh + 4),
                        im, QRectF(0, r * rowh, w * fr, rowh + 4))
        p.restore()
    for n in (1, 2):
        if 0 <= i + n < len(lines):
            ni = _line_img(st, "ks", W, i + n, lines[i + n][1] or "\u266a", small, w, align=Qt.AlignHCenter)
            p.setOpacity(0.42 / n)
            p.drawImage(QPointF(x, cy + 150 * scale + (n - 1) * 62 * scale), ni)
    p.setOpacity(1.0)


def _mini_now(p, W, H, st, scale):
    m = st.media
    if not m.get("title"):
        return
    sz = 64 * scale
    x, y = W * 0.04, H - sz - H * 0.05
    if st.cover is not None:
        path = QPainterPath()
        path.addRoundedRect(QRectF(x, y, sz, sz), 12 * scale, 12 * scale)
        p.save()
        p.setClipPath(path)
        p.drawImage(QRectF(x, y, sz, sz), st.cover)
        p.restore()
        x += sz + 16 * scale
    p.setFont(_font(SANS, 20 * scale, QFont.Bold))
    p.setPen(QColor(255, 255, 255, 235))
    p.drawText(QRectF(x, y + 2 * scale, W * 0.4, sz / 2), Qt.AlignLeft | Qt.AlignVCenter, lyrics.clean_title(m["title"]))
    p.setFont(_font(SANS, 16 * scale))
    p.setPen(QColor(255, 255, 255, 150))
    p.drawText(QRectF(x, y + sz / 2, W * 0.4, sz / 2), Qt.AlignLeft | Qt.AlignVCenter, m.get("artist", ""))


# ---------------------------------------------------------------- Vinyl: spinning record + scrolling lyrics
def _disc(st, R):
    if st.disc is None or st.disc.width() != int(R * 2):
        img = QImage(int(R * 2), int(R * 2), QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        q = QPainter(img)
        q.setRenderHint(QPainter.Antialiasing)
        g = QRadialGradient(QPointF(R, R), R)
        g.setColorAt(0, QColor(28, 28, 30))
        g.setColorAt(1, QColor(10, 10, 12))
        q.setPen(Qt.NoPen)
        q.setBrush(g)
        q.drawEllipse(QPointF(R, R), R, R)
        for k in range(int(R * 0.42), int(R * 0.97), 3):          # grooves
            q.setPen(QPen(QColor(255, 255, 255, 9 if k % 2 else 5), 1))
            q.setBrush(Qt.NoBrush)
            q.drawEllipse(QPointF(R, R), k, k)
        sheen = QLinearGradient(0, 0, R * 2, R * 2)               # fixed light reflection
        sheen.setColorAt(0.3, QColor(255, 255, 255, 0))
        sheen.setColorAt(0.5, QColor(255, 255, 255, 26))
        sheen.setColorAt(0.7, QColor(255, 255, 255, 0))
        q.setPen(Qt.NoPen)
        q.setBrush(sheen)
        q.drawEllipse(QPointF(R, R), R, R)
        q.end()
        st.disc = img
    return st.disc


def _vinyl(p, W, H, st, clock24):
    now = time.perf_counter()
    dt, st.last_t = now - st.last_t, now
    scale = H / 1080.0
    _flow_background(p, W, H, st, now)
    _flow_clock(p, W, H, scale, clock24)
    m = st.media
    R = 270 * scale
    cx, cy = W * 0.09 + R, H * 0.5 - 20 * scale
    if m.get("playing"):
        st.spin = (st.spin + dt * 33.3 / 60 * 360) % 360           # 33 1/3 rpm
    for i in range(12, 0, -1):                                     # shadow
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 8))
        p.drawEllipse(QPointF(cx + 6 * scale, cy + 16 * scale), R + i * 2 * scale, R + i * 2 * scale)
    p.drawImage(QPointF(cx - R, cy - R), _disc(st, R))
    r = R * 0.38
    p.save()
    p.translate(cx, cy)
    p.rotate(st.spin)
    path = QPainterPath()
    path.addEllipse(QPointF(0, 0), r, r)
    p.setClipPath(path)
    if st.cover is not None:
        p.drawImage(QRectF(-r, -r, r * 2, r * 2), st.cover)
    else:
        p.fillRect(QRectF(-r, -r, r * 2, r * 2), QColor.fromHsv(_hue_of(m.get("title")), 170, 200))
    p.restore()
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(12, 12, 14))
    p.drawEllipse(QPointF(cx, cy), 7 * scale, 7 * scale)
    if m.get("title"):
        p.setFont(_font(SANS, 30 * scale, QFont.Bold))
        p.setPen(QColor(255, 255, 255, 245))
        p.drawText(QRectF(cx - R, cy + R + 28 * scale, R * 2, 40 * scale), Qt.AlignHCenter,
                   lyrics.clean_title(m["title"]))
        p.setFont(_font(SANS, 21 * scale))
        p.setPen(QColor(255, 255, 255, 160))
        p.drawText(QRectF(cx - R, cy + R + 70 * scale, R * 2, 32 * scale), Qt.AlignHCenter, m.get("artist", ""))
        if st.lyr.lines:
            _flow_lyrics(p, W, H, st, scale, now)
    else:
        p.setFont(_font(SANS, 24 * scale, QFont.DemiBold))
        p.setPen(QColor(255, 255, 255, 150))
        p.drawText(QRectF(W * 0.45, H * 0.45, W * 0.47, 40 * scale), Qt.AlignLeft, "Play a song on Spotify or YouTube")


# ---------------------------------------------------------------- shared helpers for the extra templates
def _glow_img(st, tag, W, k, text, font, w, color, radius=14, align=Qt.AlignHCenter):
    """Text with a soft blurred glow of its own colour, rendered once and cached."""
    key = (tag, int(W), k)
    img = st.lines_img.get(key)
    if img is None:
        pad = radius * 3
        flags = align | Qt.AlignTop | Qt.TextWordWrap
        r = QFontMetricsF(font).boundingRect(QRectF(0, 0, w, 10000), flags, text)
        iw, ih = int(w) + pad * 2, int(r.height()) + pad * 2
        base = QImage(iw, ih, QImage.Format_RGBA8888)
        base.fill(Qt.transparent)
        q = QPainter(base)
        q.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        q.setFont(font)
        q.setPen(color)
        q.drawText(QRectF(pad, pad, w, r.height() + 4), flags, text)
        q.end()
        raw = bytes(base.constBits())[: iw * ih * 4]
        pil = Image.frombuffer("RGBA", (iw, ih), raw, "raw", "RGBA", 0, 1)
        glow = pil.filter(ImageFilter.GaussianBlur(radius))
        out = Image.alpha_composite(Image.alpha_composite(glow, glow), pil)
        data = out.tobytes()
        img = QImage(data, iw, ih, iw * 4, QImage.Format_RGBA8888).copy()
        st.lines_img[key] = img
    return img


def _line_state(st, now):
    i, _l, prog = st.lyr.at(st.pos) if st.lyr.synced else (-1, "", 0.0)
    if i != st.line_i:
        st.line_i, st.line_t = i, now
    return i, prog, now - st.line_t


def _no_lyrics_msg(st):
    m = st.media
    if not m.get("title"):
        return "Play a song on Spotify or YouTube"
    if st.lyr.loading:
        return "Finding lyrics\u2026"
    return lyrics.clean_title(m["title"])


def _cover_fill(p, img, rect, now, drift=True):
    """Draw img to cover rect (crop to fill), with a slow drift."""
    s = max(rect.width() / img.width(), rect.height() / img.height()) * (1.08 if drift else 1.0)
    dw, dh = img.width() * s, img.height() * s
    ox = rect.x() + (rect.width() - dw) / 2 + ((dw - rect.width()) * 0.4 * math.sin(now * 0.05) if drift else 0)
    oy = rect.y() + (rect.height() - dh) / 2 + ((dh - rect.height()) * 0.4 * math.cos(now * 0.04) if drift else 0)
    p.save()
    p.setClipRect(rect)
    p.drawImage(QRectF(ox, oy, dw, dh), img)
    p.restore()


# ---------------------------------------------------------------- Cinema: movie subtitles over the cover
def _cinema(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    m = st.media
    src = st.bg if st.bg is not None else None
    if src is not None:
        _cover_fill(p, src, QRectF(0, 0, W, H), now)
        p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, 60))
    else:
        _flow_background(p, W, H, st, now)
    bar = H * 0.11
    p.fillRect(QRectF(0, 0, W, bar), QColor(0, 0, 0))
    p.fillRect(QRectF(0, H - bar, W, bar), QColor(0, 0, 0))
    p.setFont(_font(SANS, 18 * scale, QFont.DemiBold))
    p.setPen(QColor(255, 255, 255, 170))
    if m.get("title"):
        p.drawText(QRectF(W * 0.04, 0, W * 0.6, bar), Qt.AlignLeft | Qt.AlignVCenter,
                   (lyrics.clean_title(m["title"]) + "   \u2014   " + m.get("artist", "")).upper())
    t = time.localtime()
    hh = time.strftime("%H:%M" if clock24 else "%I:%M %p", t)
    if not OPT["clock"]:
        hh = ""
    p.drawText(QRectF(W * 0.36, 0, W * 0.6, bar), Qt.AlignRight | Qt.AlignVCenter, hh.lstrip("0"))
    lines = st.lyr.lines
    w = W * 0.7
    x = (W - w) / 2
    font = _font(SANS, 46 * scale, QFont.DemiBold)
    if not lines or not st.lyr.synced:
        p.setFont(font)
        p.setPen(QColor(255, 255, 255, 230))
        p.drawText(QRectF(x, H - bar - 180 * scale, w, 160 * scale), Qt.AlignHCenter | Qt.AlignBottom | Qt.TextWordWrap,
                   _no_lyrics_msg(st))
        return
    i, _prog, age = _line_state(st, now)
    if i < 0:
        return
    sh = _line_img(st, "cs", W, i, lines[i][1] or "\u266a", font, w, QColor(0, 0, 0, 200), Qt.AlignHCenter)
    im = _line_img(st, "cw", W, i, lines[i][1] or "\u266a", font, w, QColor(255, 255, 255), Qt.AlignHCenter)
    y = H - bar - 40 * scale - im.height()
    f = _ease(age * 4)
    p.setOpacity(f * 0.8)
    for dx, dy in ((2, 3), (0, 3), (3, 1)):
        p.drawImage(QPointF(x + dx * scale, y + dy * scale), sh)
    p.setOpacity(f)
    p.drawImage(QPointF(x, y), im)
    p.setOpacity(1.0)


# ---------------------------------------------------------------- Neon: glowing sign on a dark wall
def _neon(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    p.fillRect(QRectF(0, 0, W, H), QColor(6, 5, 12))
    acc = QColor(st.accent)
    p.setPen(QPen(QColor(acc.red(), acc.green(), acc.blue(), 16), 1))
    step = 60 * scale
    off = (now * 12 * scale) % step                                  # slowly moving floor grid
    yy = H * 0.62
    while yy < H:
        p.drawLine(QPointF(0, yy + off), QPointF(W, yy + off))
        yy += step
    for k in range(-12, 13):
        p.drawLine(QPointF(W / 2 + k * step * 0.6, H * 0.62), QPointF(W / 2 + k * step * 3, H))
    g = QRadialGradient(QPointF(W / 2, H * 0.45), W * 0.45)
    g.setColorAt(0, QColor(acc.red(), acc.green(), acc.blue(), 40))
    g.setColorAt(1, QColor(0, 0, 0, 0))
    p.fillRect(QRectF(0, 0, W, H), g)
    t = time.localtime()
    hh = time.strftime("%H:%M" if clock24 else "%I:%M", t)
    if not OPT["clock"]:
        hh = ""
    ck = _glow_img(st, "nclock" + hh, W, 0, hh if clock24 else hh.lstrip("0"), _font(SANS, 40 * scale, QFont.Light),
                   400 * scale, QColor(255, 255, 255, 220), 10)
    p.drawImage(QPointF(W / 2 - ck.width() / 2, H * 0.05), ck)
    _mini_now(p, W, H, st, scale)
    lines = st.lyr.lines
    w = W * 0.8
    x = (W - w) / 2
    if not lines or not st.lyr.synced:
        im = _glow_img(st, "nmsg" + _no_lyrics_msg(st), W, 0, _no_lyrics_msg(st), _font(SANS, 64 * scale, QFont.Bold),
                       w, acc, 16)
        p.drawImage(QPointF(x - (im.width() - w) / 2, H * 0.4), im)
        return
    i, _prog, age = _line_state(st, now)
    if i < 0:
        return
    im = _glow_img(st, "nb", W, i, lines[i][1] or "\u266a", _font(SANS, 84 * scale, QFont.Bold), w, acc, 18)
    f = _ease(age * 2.5)                                             # smooth glow-in (no flicker)
    p.setOpacity(f)
    p.drawImage(QPointF(x - (im.width() - w) / 2, H * 0.47 - im.height() / 2 + (1 - f) * 18 * scale), im)
    if 0 <= i + 1 < len(lines):
        nx = _line_img(st, "nn", W, i + 1, lines[i + 1][1] or "\u266a", _font(SANS, 30 * scale, QFont.DemiBold), w,
                       QColor(255, 255, 255), Qt.AlignHCenter)
        p.setOpacity(0.28)
        p.drawImage(QPointF(x, H * 0.47 + im.height() / 2 - 10 * scale), nx)
    p.setOpacity(1.0)


# ---------------------------------------------------------------- Poster: bold magazine layout
def _poster(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    m = st.media
    acc = QColor(st.accent)
    p.fillRect(QRectF(0, 0, W, H), QColor(14, 13, 12))
    left = QRectF(0, 0, W * 0.4, H)
    if st.cover is not None:
        _cover_fill(p, st.cover, left, now, drift=False)
    else:
        p.fillRect(left, QColor.fromHsv(_hue_of(m.get("title")), 160, 170))
    p.fillRect(QRectF(W * 0.4, 0, 10 * scale, H), acc)                     # colour stripe
    x, w = W * 0.46, W * 0.48
    p.setFont(_font(SANS, 20 * scale, QFont.Bold))
    p.setPen(acc)
    t = time.localtime()
    p.drawText(QRectF(x, H * 0.07, w, 30 * scale), Qt.AlignLeft,
               (time.strftime("%H:%M" if clock24 else "%I:%M", t).lstrip("0") + "  /  " +
                time.strftime("%d.%m.%Y", t)) if OPT["clock"] else "")
    if m.get("title"):
        p.setFont(_font(SANS, 26 * scale, QFont.Black))
        p.setPen(QColor(255, 255, 255, 235))
        p.drawText(QRectF(x, H * 0.84, w, 40 * scale), Qt.AlignLeft, lyrics.clean_title(m["title"]).upper())
        p.setFont(_font(SANS, 20 * scale))
        p.setPen(QColor(255, 255, 255, 140))
        p.drawText(QRectF(x, H * 0.84 + 40 * scale, w, 30 * scale), Qt.AlignLeft, m.get("artist", ""))
        if m.get("dur"):
            p.fillRect(QRectF(x, H * 0.82, w, 3 * scale), QColor(255, 255, 255, 40))
            p.fillRect(QRectF(x, H * 0.82, w * min(1, st.pos / m["dur"]), 3 * scale), acc)
    lines = st.lyr.lines
    big = _font(SANS, 92 * scale, QFont.Black)
    if not lines or not st.lyr.synced:
        p.setFont(big)
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(x, H * 0.2, w, H * 0.6), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap,
                   _no_lyrics_msg(st).upper())
        return
    i, _prog, age = _line_state(st, now)
    if i < 0:
        return
    if i >= 1:
        pv = _line_img(st, "pp", W, i - 1, (lines[i - 1][1] or "").upper(), _font(SANS, 24 * scale, QFont.Bold), w, acc)
        p.setOpacity(0.9)
        p.drawImage(QPointF(x, H * 0.2), pv)
    im = _line_img(st, "pb", W, i, (lines[i][1] or "\u266a").upper(), big, w)
    f = _ease(age * 3.5)
    p.setOpacity(f)
    y = H * 0.5 - im.height() / 2
    p.save()
    p.setClipRect(QRectF(x, y - 20 * scale, w + 20, im.height() + 40 * scale))
    p.drawImage(QPointF(x - (1 - f) * 60 * scale, y), im)                   # slides in from the stripe
    p.restore()
    p.setOpacity(1.0)


# ---------------------------------------------------------------- Glass: frosted card in the middle
def _glass(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    _flow_background(p, W, H, st, now)
    m = st.media
    cw, ch = W * 0.5, H * 0.62
    cx, cy = (W - cw) / 2, (H - ch) / 2 + 20 * scale
    card = QRectF(cx, cy, cw, ch)
    for i in range(8, 0, -1):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 8))
        p.drawRoundedRect(card.adjusted(-i * 3, -i * 2 + 10, i * 3, i * 3 + 10), 40 * scale, 40 * scale)
    if st.bgbuf is not None:                                               # fake frost: extra-blurred bg inside
        path = QPainterPath()
        path.addRoundedRect(card, 34 * scale, 34 * scale)
        p.save()
        p.setClipPath(path)
        p.setOpacity(0.9)
        p.drawImage(QRectF(cx - cw * 0.1, cy - ch * 0.1, cw * 1.2, ch * 1.2), st.bgbuf.scaled(24, 14))
        p.setOpacity(1.0)
        p.fillRect(card, QColor(255, 255, 255, 30))
        p.restore()
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 70), 1.2 * scale))
    p.drawRoundedRect(card, 34 * scale, 34 * scale)
    t = time.localtime()
    hh = time.strftime("%H:%M" if clock24 else "%I:%M", t)
    if not OPT["clock"]:
        hh = ""
    p.setFont(_font(SANS, 30 * scale, QFont.Bold))
    p.setPen(QColor(255, 255, 255, 230))
    p.drawText(QRectF(0, H * 0.06, W, 40 * scale), Qt.AlignHCenter, hh if clock24 else hh.lstrip("0"))
    sz = 96 * scale
    if st.cover is not None:
        path = QPainterPath()
        path.addRoundedRect(QRectF(cx + 40 * scale, cy + 40 * scale, sz, sz), 16 * scale, 16 * scale)
        p.save()
        p.setClipPath(path)
        p.drawImage(QRectF(cx + 40 * scale, cy + 40 * scale, sz, sz), st.cover)
        p.restore()
    if m.get("title"):
        p.setFont(_font(SANS, 26 * scale, QFont.Bold))
        p.setPen(QColor(255, 255, 255, 240))
        p.drawText(QRectF(cx + 40 * scale + sz + 22 * scale, cy + 48 * scale, cw * 0.6, 36 * scale), Qt.AlignLeft,
                   lyrics.clean_title(m["title"]))
        p.setFont(_font(SANS, 19 * scale))
        p.setPen(QColor(255, 255, 255, 160))
        p.drawText(QRectF(cx + 40 * scale + sz + 22 * scale, cy + 88 * scale, cw * 0.6, 30 * scale), Qt.AlignLeft,
                   m.get("artist", ""))
    lines = st.lyr.lines
    w = cw - 100 * scale
    x = cx + 50 * scale
    mid = cy + ch * 0.6
    if not lines or not st.lyr.synced:
        p.setFont(_font(SANS, 40 * scale, QFont.Bold))
        p.setPen(QColor(255, 255, 255, 200))
        p.drawText(QRectF(x, mid - 40 * scale, w, 120 * scale), Qt.AlignHCenter | Qt.TextWordWrap, _no_lyrics_msg(st))
        return
    i, _prog, age = _line_state(st, now)
    f = _ease(age * 3.5)
    cur = _line_img(st, "gb", W, i, lines[i][1] or "\u266a", _font(SANS, 46 * scale, QFont.Bold), w,
                    align=Qt.AlignHCenter) if i >= 0 else None
    small = _font(SANS, 26 * scale, QFont.DemiBold)
    if cur is not None:
        p.setOpacity(f)
        p.drawImage(QPointF(x, mid - cur.height() / 2 + (1 - f) * 16 * scale), cur)
        if i >= 1:
            pv = _line_img(st, "gs", W, i - 1, lines[i - 1][1] or "\u266a", small, w, align=Qt.AlignHCenter)
            p.setOpacity(0.35)
            p.drawImage(QPointF(x, mid - cur.height() / 2 - pv.height() - 14 * scale), pv)
        if i + 1 < len(lines):
            nx = _line_img(st, "gs", W, i + 1, lines[i + 1][1] or "\u266a", small, w, align=Qt.AlignHCenter)
            p.setOpacity(0.45)
            p.drawImage(QPointF(x, mid + cur.height() / 2 + 14 * scale), nx)
    p.setOpacity(1.0)


# ---------------------------------------------------------------- word timing (spread the line's time over its words by length)
def _word_frac(words, prog):
    """How far each word is sung (0..1), estimating word times from character counts."""
    total = sum(len(w) + 1 for w in words) or 1
    done = prog * 1.12 * total                                     # finish just before the next line
    out, acc = [], 0
    for w in words:
        n = len(w) + 1
        out.append(max(0.0, min(1.0, (done - acc) / n)))
        acc += n
    return out


def _rows(words, fm, maxw):
    rows, row, width = [], [], 0.0
    for k, w in enumerate(words):
        ww = fm.horizontalAdvance(w + " ")
        if row and width + ww > maxw:
            rows.append(row)
            row, width = [], 0.0
        row.append(k)
        width += ww
    if row:
        rows.append(row)
    return rows


def _simple_frame(p, W, H, st, now, scale, clock24, dark=0):
    _flow_background(p, W, H, st, now)
    if dark:
        p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, dark))
    t = time.localtime()
    hh = time.strftime("%H:%M" if clock24 else "%I:%M", t)
    if not OPT["clock"]:
        hh = ""
    p.setFont(_font(SANS, 22 * scale, QFont.DemiBold))
    p.setPen(QColor(255, 255, 255, 170))
    p.drawText(QRectF(0, H * 0.05, W, 34 * scale), Qt.AlignHCenter,
               (hh if clock24 else hh.lstrip("0")) + "   \u00b7   " + time.strftime("%a %d %b", t))
    _mini_now(p, W, H, st, scale)


def _need_lines(p, W, H, st, scale, font):
    lines = st.lyr.lines
    if not lines or not st.lyr.synced:
        p.setFont(font)
        p.setPen(QColor(255, 255, 255, 220))
        p.drawText(QRectF(W * 0.1, H * 0.4, W * 0.8, 240 * scale), Qt.AlignHCenter | Qt.TextWordWrap, _no_lyrics_msg(st))
        return None
    return lines


# ---------------------------------------------------------------- Captions: TikTok / reel style, sung word in a colour box
def _captions(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    _simple_frame(p, W, H, st, now, scale, clock24, 40)
    font = _font(SANS, 80 * scale, QFont.Black)
    lines = _need_lines(p, W, H, st, scale, font)
    if not lines:
        return
    i, prog, age = _line_state(st, now)
    if i < 0:
        return
    words = (lines[i][1] or "\u266a").upper().split()
    fm = QFontMetricsF(font)
    rows = _rows(words, fm, W * 0.8)
    fr = _word_frac(words, prog)
    lh = fm.height() * 1.05
    y = H * 0.5 - lh * len(rows) / 2
    acc = QColor(st.accent)
    p.setFont(font)
    for r in rows:
        total = sum(fm.horizontalAdvance(words[k] + " ") for k in r) - fm.horizontalAdvance(" ")
        x = (W - total) / 2
        for k in r:
            w = words[k]
            ww = fm.horizontalAdvance(w)
            f = fr[k]
            pop = _ease(min(1.0, f * 4)) if f > 0 else 0
            active = 0 < f < 1 or (f >= 1 and (k + 1 >= len(words) or fr[k + 1] == 0))
            p.save()
            p.translate(x + ww / 2, y + lh / 2)
            sc = 0.8 + 0.2 * pop + (0.06 if active else 0)
            p.scale(sc, sc)
            if active:
                p.setPen(Qt.NoPen)
                p.setBrush(acc)
                p.drawRoundedRect(QRectF(-ww / 2 - 14 * scale, -lh / 2 + 4 * scale, ww + 28 * scale, lh - 8 * scale),
                                  14 * scale, 14 * scale)
            p.setPen(QColor(0, 0, 0, 120))
            p.drawText(QRectF(-ww / 2 + 4 * scale, -lh / 2 + 5 * scale, ww + 10, lh), Qt.AlignLeft | Qt.AlignVCenter, w)
            p.setPen(QColor(255, 255, 255, int(110 + 145 * pop)))
            p.drawText(QRectF(-ww / 2, -lh / 2, ww + 10, lh), Qt.AlignLeft | Qt.AlignVCenter, w)
            p.restore()
            x += fm.horizontalAdvance(w + " ")
        y += lh


# ---------------------------------------------------------------- Typewriter: letters type out with a cursor
def _typewriter(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    _simple_frame(p, W, H, st, now, scale, clock24, 110)
    font = _font("Consolas", 58 * scale, QFont.Bold)
    lines = _need_lines(p, W, H, st, scale, font)
    if not lines:
        return
    i, prog, age = _line_state(st, now)
    if i < 0:
        return
    text = lines[i][1] or "\u266a"
    n = min(len(text), int(len(text) * min(1.0, prog * 1.6 + 0.04)))   # types faster than it is sung
    shown = text[:n]
    cursor = "\u2588" if int(now * 2.2) % 2 == 0 or n < len(text) else " "
    p.setFont(font)
    rect = QRectF(W * 0.12, H * 0.36, W * 0.76, H * 0.4)
    p.setPen(QColor(st.accent))
    p.drawText(QRectF(W * 0.12, H * 0.36 - 60 * scale, W * 0.76, 50 * scale), Qt.AlignLeft,
               "> " + ("%02d" % (i + 1)))
    p.setPen(QColor(240, 240, 235))
    p.drawText(rect, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, shown + cursor)
    if i >= 1:
        p.setFont(_font("Consolas", 24 * scale))
        p.setPen(QColor(255, 255, 255, 80))
        p.drawText(QRectF(W * 0.12, H * 0.36 - 110 * scale, W * 0.76, 40 * scale), Qt.AlignLeft,
                   lines[i - 1][1])


# ---------------------------------------------------------------- Wave: words float on a slow wave
def _wave(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    _simple_frame(p, W, H, st, now, scale, clock24)
    font = _font(SANS, 72 * scale, QFont.Bold)
    lines = _need_lines(p, W, H, st, scale, font)
    if not lines:
        return
    i, prog, age = _line_state(st, now)
    if i < 0:
        return
    words = (lines[i][1] or "\u266a").split()
    fm = QFontMetricsF(font)
    rows = _rows(words, fm, W * 0.8)
    fr = _word_frac(words, prog)
    lh = fm.height() * 1.2
    y0 = H * 0.5 - lh * len(rows) / 2
    p.setFont(font)
    acc = QColor(st.accent)
    for ri, r in enumerate(rows):
        total = sum(fm.horizontalAdvance(words[k] + " ") for k in r)
        x = (W - total) / 2
        for k in r:
            w = words[k]
            f = _ease(min(1.0, fr[k] * 3 + 0.25))
            dy = math.sin(now * 2.2 + k * 0.7) * 14 * scale + (1 - f) * 40 * scale
            col = QColor(255, 255, 255) if fr[k] < 1 or k == len(words) - 1 else QColor(255, 255, 255)
            if 0 < fr[k] < 1:
                col = acc.lighter(130)
            col.setAlpha(int(255 * f))
            p.setPen(col)
            p.drawText(QPointF(x, y0 + ri * lh + fm.ascent() + dy), w)
            x += fm.horizontalAdvance(w + " ")


# ---------------------------------------------------------------- Outline: huge hollow letters that fill as sung
def _outline(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    _simple_frame(p, W, H, st, now, scale, clock24, 120)
    font = _font(SANS, 120 * scale, QFont.Black)
    lines = _need_lines(p, W, H, st, scale, _font(SANS, 60 * scale, QFont.Black))
    if not lines:
        return
    i, prog, age = _line_state(st, now)
    if i < 0:
        return
    words = (lines[i][1] or "\u266a").upper().split()
    fm = QFontMetricsF(font)
    if len(words) > 6:
        font = _font(SANS, 92 * scale, QFont.Black)
        fm = QFontMetricsF(font)
    rows = _rows(words, fm, W * 0.86)
    fr = _word_frac(words, prog)
    lh = fm.height() * 0.95
    y = H * 0.52 - lh * len(rows) / 2
    f0 = _ease(age * 3)
    acc = QColor(st.accent)
    for r in rows:
        total = sum(fm.horizontalAdvance(words[k] + " ") for k in r) - fm.horizontalAdvance(" ")
        x = (W - total) / 2
        for k in r:
            w = words[k]
            path = QPainterPath()
            path.addText(QPointF(x, y + fm.ascent()), font, w)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, int(150 * f0)), 2.2 * scale))
            p.drawPath(path)
            if fr[k] > 0:
                ww = fm.horizontalAdvance(w)
                p.save()
                p.setClipRect(QRectF(x - 4, y, (ww + 8) * fr[k], lh + 10))
                p.setPen(Qt.NoPen)
                p.setBrush(acc if 0 < fr[k] < 1 else QColor(255, 255, 255))
                p.drawPath(path)
                p.restore()
            x += fm.horizontalAdvance(w + " ")
        y += lh


# ---------------------------------------------------------------- VHS: retro tape, RGB split + scanlines
def _vhs(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    if st.bg is not None:
        _cover_fill(p, st.bg, QRectF(0, 0, W, H), now)
        p.fillRect(QRectF(0, 0, W, H), QColor(10, 0, 30, 120))
    else:
        _flow_background(p, W, H, st, now)
    font = _font("Consolas", 22 * scale, QFont.Bold)
    p.setFont(font)
    p.setPen(QColor(255, 255, 255, 210))
    p.drawText(QRectF(W * 0.04, H * 0.05, W * 0.4, 40 * scale), Qt.AlignLeft,
               "PLAY \u25b6" if st.media.get("playing") else "PAUSE \u2759\u2759")
    t = time.localtime()
    p.drawText(QRectF(W * 0.56, H * 0.05, W * 0.4, 40 * scale), Qt.AlignRight,
               time.strftime("%b %d %Y  %H:%M" if clock24 else "%b %d %Y  %I:%M %p", t).upper() if OPT["clock"] else "")
    if st.media.get("title"):
        p.drawText(QRectF(W * 0.04, H * 0.9, W * 0.9, 40 * scale), Qt.AlignLeft,
                   (lyrics.clean_title(st.media["title"]) + " - " + st.media.get("artist", "")).upper() +
                   "   SP " + _fmt(st.pos))
    big = _font(SANS, 84 * scale, QFont.Black)
    lines = st.lyr.lines
    text = None
    age = 9
    if lines and st.lyr.synced:
        i, prog, age = _line_state(st, now)
        if i >= 0:
            text = (lines[i][1] or "\u266a").upper()
    if text is None:
        text = _no_lyrics_msg(st).upper()
    rect = QRectF(W * 0.08, H * 0.32, W * 0.84, H * 0.4)
    p.setFont(big)
    jit = (3 + (12 if age < 0.25 else 0) * (1 if int(now * 30) % 2 else -1)) * scale   # tracking glitch on change
    for col, dx in ((QColor(255, 0, 80, 170), -jit), (QColor(0, 220, 255, 170), jit)):
        p.setPen(col)
        p.drawText(rect.translated(dx, 0), Qt.AlignCenter | Qt.TextWordWrap, text)
    p.setPen(QColor(255, 255, 255))
    p.drawText(rect, Qt.AlignCenter | Qt.TextWordWrap, text)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 55))
    y = 0.0
    while y < H:                                                     # scanlines
        p.drawRect(QRectF(0, y, W, 1.5 * scale))
        y += 4 * scale
    band = (now * 120 * scale) % (H + 200 * scale) - 100 * scale       # rolling tracking band
    p.fillRect(QRectF(0, band, W, 40 * scale), QColor(255, 255, 255, 14))


# ---------------------------------------------------------------- Elegant: italic serif, slow fades
def _elegant(p, W, H, st, clock24):
    now = time.perf_counter()
    scale = H / 1080.0
    _flow_background(p, W, H, st, now)
    p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, 90))
    t = time.localtime()
    hh = time.strftime("%H:%M" if clock24 else "%I:%M", t)
    if not OPT["clock"]:
        hh = ""
    p.setFont(_font(SERIF, 34 * scale, QFont.Normal, True))
    p.setPen(QColor(255, 255, 255, 200))
    p.drawText(QRectF(0, H * 0.06, W, 50 * scale), Qt.AlignHCenter, hh if clock24 else hh.lstrip("0"))
    p.setPen(QPen(QColor(255, 255, 255, 90), 1 * scale))
    p.drawLine(QPointF(W / 2 - 40 * scale, H * 0.06 + 62 * scale), QPointF(W / 2 + 40 * scale, H * 0.06 + 62 * scale))
    m = st.media
    if m.get("title"):
        p.setFont(_font(SERIF, 20 * scale, QFont.Normal, True))
        p.setPen(QColor(255, 255, 255, 160))
        p.drawText(QRectF(0, H * 0.88, W, 34 * scale), Qt.AlignHCenter,
                   lyrics.clean_title(m["title"]) + "  \u2014  " + m.get("artist", ""))
    font = _font(SERIF, 62 * scale, QFont.Normal, True)
    lines = _need_lines(p, W, H, st, scale, font)
    if not lines:
        return
    i, prog, age = _line_state(st, now)
    if i < 0:
        return
    w = W * 0.7
    x = (W - w) / 2
    cur = _line_img(st, "eb", W, i, lines[i][1] or "\u266a", font, w, align=Qt.AlignHCenter)
    f = _ease(age * 1.6)
    if i >= 1 and age < 0.8:                                          # previous line fades out upward
        pv = _line_img(st, "eb", W, i - 1, lines[i - 1][1] or "\u266a", font, w, align=Qt.AlignHCenter)
        p.setOpacity(max(0.0, 1 - age / 0.8))
        p.drawImage(QPointF(x, H * 0.47 - pv.height() / 2 - age * 60 * scale), pv)
    p.setOpacity(f)
    p.drawImage(QPointF(x, H * 0.47 - cur.height() / 2 + (1 - f) * 30 * scale), cur)
    p.setOpacity(1.0)


FULL = {"flow": _flow, "karaoke": _karaoke, "vinyl": _vinyl, "cinema": _cinema, "neon": _neon,
        "poster": _poster, "glass": _glass, "captions": _captions, "typewriter": _typewriter, "wave": _wave,
        "outline": _outline, "vhs": _vhs, "elegant": _elegant}
DRAW = {"constellation": _constellation, "bold": _bold, "minimal": _minimal}


def paint(p, W, H, st, style, clock24=False):
    """Draw one frame. W, H in logical pixels of the painter."""
    now = time.perf_counter()
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
    key = (OPT["size"], OPT["color"])
    if key != st.opt_key:                                   # text size / colour changed: re-render cached text
        st.opt_key = key
        st.lines_img = {}
        st.layout = {}
    st.accent = QColor(OPT["color"]) if OPT["color"] else st.auto_accent
    if style in FULL:
        FULL[style](p, W, H, st, clock24)
        return
    scale = H / 1080.0
    _background(p, W, H, st, now)
    _clock(p, W, H, H * 0.08, 150 * scale, clock24)
    i, line, prog = st.lyr.at(st.pos)
    if i != st.line_i:
        st.line_i, st.line_t = i, now
    age = now - st.line_t
    m = st.media
    if line:
        DRAW.get(style, _constellation)(p, W, H, st, i, line, prog, age, scale)
    elif m.get("title"):                     # music but no synced lyrics: show the song big
        p.setFont(_font(SANS, 64 * scale, QFont.Black))
        _glow_text(p, QRectF(W * 0.1, H * 0.48, W * 0.8, 90 * scale), Qt.AlignHCenter | Qt.AlignTop,
                   m["title"], p.font(), QColor(255, 255, 255), st.accent, 10)
        p.setFont(_font(SANS, 24 * scale))
        p.setPen(QColor(255, 255, 255, 170))
        hint = m.get("artist", "") + ("   ·   finding lyrics…" if st.lyr.loading else "")
        p.drawText(QRectF(0, H * 0.48 + 96 * scale, W, 40 * scale), Qt.AlignHCenter, hint)
    else:
        p.setFont(_font(SANS, 22 * scale))
        p.setPen(QColor(255, 255, 255, 130))
        p.drawText(QRectF(0, H * 0.55, W, 40 * scale), Qt.AlignHCenter, "Play a song — lyrics appear here")
    _now_playing(p, W, H, st, scale)


CONTINUOUS = {"karaoke": 30, "captions": 30, "outline": 30, "wave": 30, "vinyl": 30, "neon": 24, "vhs": 24,
              "constellation": 30, "bold": 30}


def need_fps(style, st, now):
    """How many frames per second this style needs right now (the wallpaper repaints no faster)."""
    if not st.media.get("title"):
        return 2
    i = st.lyr.at(st.pos)[0] if st.lyr.synced else -1
    if i != st.line_i or now - st.line_t < 1.2:                # a line just changed: animate smoothly
        return 60
    if style in ("flow", "vinyl") and abs(max(0, i) - st.scroll) > 0.002:
        return 60
    return CONTINUOUS.get(style, 6)                            # still: clock, progress bar, slow colour drift


def demo_state():
    """A fake song so previews/thumbnails show what the style looks like."""
    st = MusicState()
    st.lyr.key = ("demo", "demo")
    st.lyr.synced = True
    st.lyr.lines = [(0.0, "city lights are calling out my name"), (4.0, "we were made to glow forever"),
                    (8.0, "hold on to the night")]
    st.media = {"title": "Midnight Drive", "artist": "Pixel Notch", "dur": 200.0, "playing": True}
    st.pos = 5.6
    return st


def thumbnail(style, w, h):
    st = demo_state()
    img = QImage(960, 540, QImage.Format_RGB32)
    p = QPainter(img)
    st.line_i = st.lyr.at(st.pos)[0]
    st.line_t = time.perf_counter() - 3
    paint(p, 960, 540, st, style)
    p.end()
    return img.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
