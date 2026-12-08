"""Theme artwork for Pixel Notch.

1. generate(theme)  - original procedural art from each theme's signature motifs
                      (rings, moon & crows, flames, lightning, waves, petals...), drawn in the
                      theme palette. No copyrighted character images are used.
2. panel_picture()  - colour-matches any picture (user's own or generated) to the theme with a
                      gradient map, adds a soft bloom and fades its edges into the glass panel.
"""
import io
import math
import os
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

import config

GEN_DIR = os.path.join(config.THEME_DIR, "_gen")
GEN_VERSION = 3
GW, GH = 760, 460          # generated art size
os.makedirs(GEN_DIR, exist_ok=True)


# ---------- colour helpers ----------
def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def rgba(c, a):
    return (c[0], c[1], c[2], int(a))


def h_fade(w, h):
    """L mask: 0 at left -> 255 at right."""
    return Image.linear_gradient("L").rotate(90).resize((w, h))


class Ctx:
    """Drawing context: base image + helpers that draw glowing shapes."""

    def __init__(self, t, seed):
        self.t = t
        self.A, self.B, self.T = rgb(t["accent"]), rgb(t["accent2"]), rgb(t["tint"])
        self.W, self.H = GW, GH
        self.r = random.Random(seed)
        base = Image.new("RGB", (GW, GH))
        top = mix(self.T, (0, 0, 0), 0.2)
        bot = mix(self.T, self.A, 0.28)
        d = ImageDraw.Draw(base)
        for y in range(GH):
            d.line([(0, y), (GW, y)], fill=mix(top, bot, y / GH))
        self.img = base.convert("RGBA")

    def layer(self):
        return Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))

    def add(self, lay, glow=0, glow_strength=1.0):
        if glow:
            g = lay.filter(ImageFilter.GaussianBlur(glow))
            if glow_strength != 1.0:
                g.putalpha(g.getchannel("A").point(lambda v: min(255, int(v * glow_strength))))
            self.img.alpha_composite(g)
        self.img.alpha_composite(lay)

    def faded(self, lay):
        lay.putalpha(ImageChops.multiply(lay.getchannel("A"), h_fade(self.W, self.H)))
        return lay

    def blob(self, x, y, rx, ry, col, a=120, blur=60):
        lay = self.layer()
        ImageDraw.Draw(lay).ellipse((x - rx, y - ry, x + rx, y + ry), fill=rgba(col, a))
        self.img.alpha_composite(lay.filter(ImageFilter.GaussianBlur(blur)))

    # ---- motifs ----
    def rings(self, cx, cy, n, col, step=26, width=5, glow=10):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for i in range(n):
            rr = 30 + i * step
            d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=rgba(col, max(40, 230 - i * 14)), width=width)
        self.add(lay, glow, 1.6)

    def moon(self, cx, cy, rr, col, crescent=False):
        self.blob(cx, cy, rr * 1.9, rr * 1.9, col, 110, 50)
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=rgba(col, 255))
        if crescent:
            d.ellipse((cx - rr * 0.55, cy - rr * 1.05, cx + rr * 1.35, cy + rr * 0.85), fill=(0, 0, 0, 0))
        self.add(lay, 6)

    def crows(self, n, col=(8, 6, 10)):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for _ in range(n):
            x, y = self.r.uniform(80, self.W - 40), self.r.uniform(40, self.H - 120)
            s = self.r.uniform(12, 30)
            d.polygon([(x - s * 1.8, y - s * 0.3), (x - s * 0.5, y - s * 0.15), (x, y + s * 0.25),
                       (x + s * 0.5, y - s * 0.15), (x + s * 1.8, y - s * 0.35), (x + s * 0.4, y + s * 0.2),
                       (x, y + s * 0.5), (x - s * 0.4, y + s * 0.2)], fill=rgba(col, 240))
        self.add(lay)

    def flames(self, n, c1, c2, base_y=None):
        base_y = base_y or self.H + 20
        for k, (col, a) in enumerate(((c1, 200), (c2, 230))):
            lay = self.layer()
            d = ImageDraw.Draw(lay)
            for _ in range(n):
                x = self.r.uniform(0, self.W)
                h = self.r.uniform(160, 380) * (1 - k * 0.35)
                w = self.r.uniform(40, 90) * (1 - k * 0.3)
                pts = []
                for i in range(21):
                    t = i / 20
                    pts.append((x - w * (1 - t) + math.sin(t * 9 + x) * w * 0.25, base_y - h * t))
                for i in range(20, -1, -1):
                    t = i / 20
                    pts.append((x + w * (1 - t) + math.sin(t * 7 + x * 1.3) * w * 0.25, base_y - h * t))
                d.polygon(pts, fill=rgba(col, a))
            self.add(lay.filter(ImageFilter.GaussianBlur(5)), 22, 1.4)

    def bolts(self, n, col, core=(255, 255, 255)):
        for _ in range(n):
            lay = self.layer()
            d = ImageDraw.Draw(lay)
            x, y = self.r.uniform(120, self.W), -10
            pts = [(x, y)]
            while y < self.H:
                x += self.r.uniform(-55, 55)
                y += self.r.uniform(30, 70)
                pts.append((x, y))
                if self.r.random() < 0.25:   # branch
                    bx, by = x, y
                    br = [(bx, by)]
                    for _ in range(3):
                        bx += self.r.uniform(-60, 60)
                        by += self.r.uniform(20, 50)
                        br.append((bx, by))
                    d.line(br, fill=rgba(col, 200), width=3)
            d.line(pts, fill=rgba(col, 255), width=9)
            d.line(pts, fill=rgba(core, 255), width=3)
            self.add(lay, 14, 2.0)

    def spiral(self, cx, cy, turns, col, width=8):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        pts = []
        for i in range(turns * 90):
            a = i / 90 * 2 * math.pi
            rr = 6 + i * 0.75
            pts.append((cx + math.cos(a) * rr, cy + math.sin(a) * rr))
        d.line(pts, fill=rgba(col, 240), width=width, joint="curve")
        self.add(lay, 12, 1.5)

    def checker(self, cell, c1, c2, alpha=150):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for yi in range(self.H // cell + 1):
            for xi in range(self.W // cell + 1):
                col = c1 if (xi + yi) % 2 else c2
                d.rectangle((xi * cell, yi * cell, xi * cell + cell, yi * cell + cell), fill=rgba(col, alpha))
        self.add(self.faded(lay))

    def scales(self, size, col, alpha=170):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        h = size * 0.87
        for yi in range(int(self.H / h) + 1):
            for xi in range(-1, int(self.W / size) + 2):
                x = xi * size + (size / 2 if yi % 2 else 0)
                y = yi * h
                if (xi + yi) % 2 == 0:
                    d.polygon([(x, y), (x + size / 2, y + h), (x - size / 2, y + h)], fill=rgba(col, alpha))
        self.add(self.faded(lay))

    def asanoha(self, size, col, alpha=150):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        h = size * math.sqrt(3) / 2
        for yi in range(int(self.H / h) + 2):
            for xi in range(int(self.W / size) + 2):
                cx = xi * size + (size / 2 if yi % 2 else 0)
                cy = yi * h
                for k in range(6):
                    a = k * math.pi / 3
                    d.line([(cx, cy), (cx + math.cos(a) * size * 0.58, cy + math.sin(a) * size * 0.58)],
                           fill=rgba(col, alpha), width=2)
        self.add(self.faded(lay), 3)

    def waves(self, n, col, amp=22, y0=None, width=5):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        y0 = y0 if y0 is not None else self.H * 0.55
        for k in range(n):
            pts = [(x, y0 + k * 30 + math.sin(x / 60 + k) * amp * (1 + k * 0.15)) for x in range(-10, self.W + 10, 6)]
            d.line(pts, fill=rgba(col, max(60, 230 - k * 20)), width=width)
            for x in range(0, self.W, 120):     # curling crests
                cy = y0 + k * 30 + math.sin(x / 60 + k) * amp
                d.arc((x - 14, cy - 28, x + 14, cy), 200, 360, fill=rgba(col, 200), width=max(1, width - 1))
        self.add(lay, 8, 1.3)

    def petals(self, n, col, size=(10, 22)):
        lay = self.layer()
        for _ in range(n):
            s = self.r.uniform(*size)
            p = Image.new("RGBA", (int(s * 2.4), int(s * 2.4)), (0, 0, 0, 0))
            ImageDraw.Draw(p).ellipse((s * 0.7, s * 0.2, s * 1.7, s * 2.2), fill=rgba(col, self.r.randint(150, 240)))
            p = p.rotate(self.r.uniform(0, 360), resample=Image.BICUBIC)
            lay.alpha_composite(p, (int(self.r.uniform(0, self.W - s * 2.4)), int(self.r.uniform(0, self.H - s * 2.4))))
        self.add(lay, 4)

    def sparkles(self, n, col, size=(3, 12)):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for _ in range(n):
            x, y, s = self.r.uniform(0, self.W), self.r.uniform(0, self.H), self.r.uniform(*size)
            d.polygon([(x, y - s * 2), (x + s * 0.4, y - s * 0.4), (x + s * 2, y), (x + s * 0.4, y + s * 0.4),
                       (x, y + s * 2), (x - s * 0.4, y + s * 0.4), (x - s * 2, y), (x - s * 0.4, y - s * 0.4)],
                      fill=rgba(col, 240))
        self.add(lay, 6, 1.8)

    def embers(self, n, col):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for _ in range(n):
            x, y, s = self.r.uniform(0, self.W), self.r.uniform(0, self.H), self.r.uniform(1.5, 4.5)
            d.ellipse((x - s, y - s, x + s, y + s), fill=rgba(col, self.r.randint(140, 255)))
        self.add(lay, 5, 2.0)

    def slashes(self, n, col, angle=-30):
        for _ in range(n):
            lay = self.layer()
            d = ImageDraw.Draw(lay)
            cx, cy = self.r.uniform(150, self.W - 50), self.r.uniform(80, self.H - 80)
            L = self.r.uniform(380, 700)
            a = math.radians(angle + self.r.uniform(-12, 12))
            dx, dy = math.cos(a) * L / 2, math.sin(a) * L / 2
            nx, ny = -math.sin(a) * 7, math.cos(a) * 7
            d.polygon([(cx - dx, cy - dy), (cx + nx, cy + ny), (cx + dx, cy + dy), (cx - nx, cy - ny)],
                      fill=rgba(col, 240))
            d.line([(cx - dx * 0.9, cy - dy * 0.9), (cx + dx * 0.9, cy + dy * 0.9)], fill=(255, 255, 255, 230), width=2)
            self.add(lay, 12, 1.8)

    def sunburst(self, cx, cy, rays, col, alpha=70):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        R = max(self.W, self.H) * 1.3
        for i in range(rays):
            a0 = i * 2 * math.pi / rays
            a1 = a0 + math.pi / rays * 0.6
            d.polygon([(cx, cy), (cx + math.cos(a0) * R, cy + math.sin(a0) * R),
                       (cx + math.cos(a1) * R, cy + math.sin(a1) * R)], fill=rgba(col, alpha))
        self.add(lay.filter(ImageFilter.GaussianBlur(3)))

    def drips(self, n, col):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for _ in range(n):
            x = self.r.uniform(0, self.W)
            L = self.r.uniform(60, 300)
            w = self.r.uniform(4, 12)
            d.rectangle((x - w / 2, 0, x + w / 2, L), fill=rgba(col, 235))
            d.ellipse((x - w, L - w, x + w, L + w), fill=rgba(col, 235))
        self.add(lay, 4)

    def ruled(self, col, gap=34):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for y in range(gap, self.H, gap):
            d.line([(0, y), (self.W, y)], fill=rgba(col, 45), width=1)
        d.line([(70, 0), (70, self.H)], fill=rgba(col, 70), width=2)
        self.add(lay)

    def chains(self, col, y0=None):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        y = y0 if y0 is not None else self.H * 0.35
        for i, x in enumerate(range(-20, self.W + 40, 34)):
            yy = y + math.sin(x / 120) * 60
            if i % 2:
                d.ellipse((x - 22, yy - 9, x + 22, yy + 9), outline=rgba(col, 230), width=6)
            else:
                d.ellipse((x - 9, yy - 18, x + 9, yy + 18), outline=rgba(col, 230), width=6)
        self.add(lay, 6, 1.2)

    def sawtooth(self, col, y=None, tooth=26):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        y = y if y is not None else self.H * 0.6
        pts = [(0, y)]
        for x in range(0, self.W + tooth, tooth):
            pts += [(x + tooth / 2, y - tooth * 0.9), (x + tooth, y)]
        pts += [(self.W, y + 40), (0, y + 40)]
        d.polygon(pts, fill=rgba(col, 230))
        self.add(lay, 10, 1.3)

    def hearts(self, n, col, size=(10, 26)):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for _ in range(n):
            x, y, s = self.r.uniform(0, self.W), self.r.uniform(0, self.H), self.r.uniform(*size)
            d.ellipse((x - s, y - s * 0.6, x, y + s * 0.4), fill=rgba(col, 220))
            d.ellipse((x, y - s * 0.6, x + s, y + s * 0.4), fill=rgba(col, 220))
            d.polygon([(x - s * 0.97, y), (x + s * 0.97, y), (x, y + s * 1.15)], fill=rgba(col, 220))
        self.add(lay, 6, 1.4)

    def roses(self, n, col, leaf=None):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for _ in range(n):
            x, y, s = self.r.uniform(60, self.W), self.r.uniform(40, self.H), self.r.uniform(22, 50)
            if leaf:
                d.ellipse((x - s * 1.7, y + s * 0.2, x - s * 0.3, y + s * 0.9), fill=rgba(leaf, 200))
            for k in range(5):
                rr = s * (1 - k * 0.18)
                d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=rgba(mix(col, (0, 0, 0), k * 0.12), 240))
                d.arc((x - rr * 0.8, y - rr * 0.8, x + rr * 0.8, y + rr * 0.8), 200 + k * 50, 340 + k * 50,
                      fill=rgba(mix(col, (0, 0, 0), 0.45), 255), width=3)
        self.add(lay, 8)

    def butterflies(self, n, c1, c2):
        lay = self.layer()
        for _ in range(n):
            s = self.r.uniform(16, 34)
            b = Image.new("RGBA", (int(s * 4), int(s * 4)), (0, 0, 0, 0))
            d = ImageDraw.Draw(b)
            c = s * 2
            d.ellipse((c - s * 1.5, c - s * 1.3, c - s * 0.05, c + s * 0.1), fill=rgba(c1, 220))
            d.ellipse((c + s * 0.05, c - s * 1.3, c + s * 1.5, c + s * 0.1), fill=rgba(c1, 220))
            d.ellipse((c - s * 1.0, c - s * 0.1, c - s * 0.05, c + s * 1.0), fill=rgba(c2, 220))
            d.ellipse((c + s * 0.05, c - s * 0.1, c + s * 1.0, c + s * 1.0), fill=rgba(c2, 220))
            d.line([(c, c - s * 1.1), (c, c + s * 0.9)], fill=(20, 15, 30, 255), width=3)
            b = b.rotate(self.r.uniform(-35, 35), resample=Image.BICUBIC)
            lay.alpha_composite(b, (int(self.r.uniform(0, self.W - s * 4)), int(self.r.uniform(0, self.H - s * 4))))
        self.add(lay, 10, 1.6)

    def magic_circle(self, cx, cy, rr, col):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for f in (1, 0.82, 0.5):
            d.ellipse((cx - rr * f, cy - rr * f, cx + rr * f, cy + rr * f), outline=rgba(col, 230), width=3)
        pts = [(cx + math.cos(-math.pi / 2 + k * 4 * math.pi / 5) * rr * 0.82,
                cy + math.sin(-math.pi / 2 + k * 4 * math.pi / 5) * rr * 0.82) for k in range(6)]
        d.line(pts, fill=rgba(col, 220), width=3)
        for k in range(48):
            a = k * 2 * math.pi / 48
            d.line([(cx + math.cos(a) * rr * 0.86, cy + math.sin(a) * rr * 0.86),
                    (cx + math.cos(a) * rr * 0.96, cy + math.sin(a) * rr * 0.96)], fill=rgba(col, 200), width=2)
        self.add(lay, 10, 1.8)

    def clock(self, cx, cy, rr, col, hand=(255, 255, 255)):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=rgba(col, 240), width=6)
        for k in range(12):
            a = k * math.pi / 6
            d.line([(cx + math.cos(a) * rr * 0.8, cy + math.sin(a) * rr * 0.8),
                    (cx + math.cos(a) * rr * 0.93, cy + math.sin(a) * rr * 0.93)], fill=rgba(col, 230), width=5)
        d.line([(cx, cy), (cx + rr * 0.45, cy - rr * 0.35)], fill=rgba(hand, 240), width=7)
        d.line([(cx, cy), (cx - rr * 0.15, cy - rr * 0.75)], fill=rgba(hand, 240), width=4)
        self.add(lay, 12, 1.5)

    def notes(self, n, col):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for _ in range(n):
            x, y, s = self.r.uniform(0, self.W), self.r.uniform(40, self.H), self.r.uniform(10, 20)
            d.ellipse((x - s, y - s * 0.7, x + s, y + s * 0.7), fill=rgba(col, 230))
            d.line([(x + s * 0.9, y), (x + s * 0.9, y - s * 3.4)], fill=rgba(col, 230), width=4)
            d.line([(x + s * 0.9, y - s * 3.4), (x + s * 2.2, y - s * 2.6)], fill=rgba(col, 230), width=4)
        self.add(lay, 7, 1.5)

    def bubbles(self, n, col):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for _ in range(n):
            x, y, s = self.r.uniform(0, self.W), self.r.uniform(0, self.H), self.r.uniform(10, 46)
            d.ellipse((x - s, y - s, x + s, y + s), outline=rgba(col, 200), width=3, fill=rgba(col, 35))
            d.ellipse((x - s * 0.55, y - s * 0.6, x - s * 0.15, y - s * 0.25), fill=(255, 255, 255, 200))
        self.add(lay, 5)

    def grid(self, col, horizon=None):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        hz = horizon or self.H * 0.55
        for k in range(1, 14):
            y = hz + (self.H - hz) * (k / 13) ** 1.8
            d.line([(0, y), (self.W, y)], fill=rgba(col, 200), width=2)
        for k in range(-14, 15):
            d.line([(self.W / 2 + k * 18, hz), (self.W / 2 + k * 120, self.H)], fill=rgba(col, 200), width=2)
        self.add(lay, 6, 1.6)

    def ribbon(self, col, y0=None, thick=34):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        y0 = y0 if y0 is not None else self.H * 0.45
        top = [(x, y0 + math.sin(x / 110) * 70) for x in range(-10, self.W + 10, 8)]
        bot = [(x, y + thick * (0.6 + 0.4 * math.sin(x / 70))) for x, y in reversed(top)]
        d.polygon(top + bot, fill=rgba(col, 235))
        self.add(lay, 10, 1.4)

    def envelopes(self, n, col):
        lay = self.layer()
        d = ImageDraw.Draw(lay)
        for _ in range(n):
            x, y, s = self.r.uniform(0, self.W), self.r.uniform(0, self.H), self.r.uniform(24, 46)
            d.rectangle((x - s, y - s * 0.65, x + s, y + s * 0.65), outline=rgba(col, 230), width=3)
            d.line([(x - s, y - s * 0.65), (x, y + s * 0.1), (x + s, y - s * 0.65)], fill=rgba(col, 230), width=3)
        self.add(lay, 6, 1.3)

    def smoke(self, n, col):
        for _ in range(n):
            self.blob(self.r.uniform(0, self.W), self.r.uniform(0, self.H), self.r.uniform(80, 200),
                      self.r.uniform(40, 110), col, self.r.randint(50, 110), 45)


WHITE = (255, 255, 255)


def compose(c):
    """Per-theme recipes built from the motifs above. c.A / c.B = accents, c.T = tint."""
    t, W, H, A, B = c.t["id"], c.W, c.H, c.A, c.B
    recipes = {
        # ---- male ----
        "gojo": lambda: (c.blob(W * 0.62, H * 0.45, 260, 200, A, 90), c.rings(W * 0.62, H * 0.45, 9, (150, 215, 255)),
                         c.moon(W * 0.62, H * 0.45, 26, WHITE), c.sparkles(40, (200, 235, 255), (2, 6))),
        "sukuna": lambda: (c.flames(14, (120, 0, 10), A), c.slashes(4, A, -55), c.embers(80, (255, 120, 90))),
        "itachi": lambda: (c.moon(W * 0.66, H * 0.36, 95, A), c.crows(22), c.petals(25, (140, 0, 20))),
        "naruto": lambda: (c.blob(W * 0.6, H * 0.5, 240, 200, A, 110), c.spiral(W * 0.6, H * 0.5, 5, B),
                           c.embers(90, (255, 200, 80))),
        "sasuke": lambda: (c.smoke(6, (60, 30, 140)), c.bolts(5, A, (230, 230, 255)), c.sparkles(30, B, (2, 6))),
        "levi": lambda: (c.smoke(8, (140, 150, 145)), c.slashes(5, (200, 210, 205), -20), c.embers(40, WHITE)),
        "eren": lambda: (c.smoke(10, (150, 130, 110)), c.flames(9, (200, 70, 20), (255, 170, 80)), c.embers(90, (255, 170, 90))),
        "zoro": lambda: (c.smoke(5, (10, 80, 40)), c.slashes(3, A, -35), c.slashes(2, A, 25), c.embers(40, A)),
        "luffy": lambda: (c.sunburst(W * 0.62, H * 0.5, 22, B, 60), c.moon(W * 0.62, H * 0.5, 70, (255, 245, 220)),
                          c.sparkles(30, WHITE, (3, 9))),
        "tanjiro": lambda: (c.checker(38, (20, 120, 100), (10, 14, 14), 140), c.waves(5, (90, 200, 255), 24, H * 0.42),
                            c.embers(30, B)),
        "zenitsu": lambda: (c.scales(52, A, 140), c.bolts(4, A, WHITE)),
        "rengoku": lambda: (c.flames(16, (255, 90, 0), B), c.embers(120, (255, 210, 120))),
        "killua": lambda: (c.smoke(5, (60, 90, 160)), c.bolts(5, (130, 200, 255), WHITE), c.sparkles(30, WHITE, (2, 5))),
        "goku": lambda: (c.blob(W * 0.6, H * 0.6, 280, 260, A, 120), c.flames(12, A, (255, 230, 120)),
                         c.sparkles(30, (120, 170, 255), (3, 8))),
        "vegeta": lambda: (c.blob(W * 0.6, H * 0.6, 280, 260, A, 120), c.flames(12, A, (180, 220, 255)),
                           c.embers(60, B)),
        "light": lambda: (c.ruled(WHITE), c.drips(14, A), c.moon(W * 0.75, H * 0.3, 40, (200, 0, 20))),
        "kakashi": lambda: (c.smoke(7, (120, 135, 160)), c.bolts(3, (150, 190, 255), WHITE), c.petals(14, (90, 140, 90))),
        "toji": lambda: (c.smoke(10, (40, 80, 55)), c.chains((150, 160, 150))),
        "denji": lambda: (c.sawtooth((200, 210, 220), H * 0.62), c.embers(140, B), c.drips(8, B)),
        "ichigo": lambda: (c.moon(W * 0.68, H * 0.38, 90, (240, 235, 230), crescent=True), c.slashes(3, A, -30),
                           c.embers(50, A)),
        # ---- female ----
        "makima": lambda: (c.rings(W * 0.6, H * 0.45, 8, B, 22, 4, 8), c.rings(W * 0.6, H * 0.45, 3, A, 22, 6, 12),
                           c.chains((200, 70, 60), H * 0.8)),
        "power": lambda: (c.drips(12, A), c.hearts(12, B), c.sparkles(25, WHITE, (2, 6))),
        "mikasa": lambda: (c.smoke(5, (60, 60, 60)), c.ribbon(A, H * 0.42, 40), c.slashes(2, (220, 225, 230), -25)),
        "nezuko": lambda: (c.asanoha(46, A, 120), c.flames(8, (255, 80, 150), (255, 170, 210)), c.petals(20, A)),
        "zero_two": lambda: (c.blob(W * 0.6, H * 0.4, 260, 180, B, 90), c.petals(60, A), c.sparkles(25, WHITE, (2, 6))),
        "rem": lambda: (c.blob(W * 0.6, H * 0.45, 250, 200, A, 90), c.petals(40, (200, 225, 255)), c.sparkles(50, WHITE, (2, 5))),
        "ram": lambda: (c.blob(W * 0.6, H * 0.45, 250, 200, A, 90), c.petals(45, B), c.sparkles(40, WHITE, (2, 5))),
        "marin": lambda: (c.hearts(16, A), c.sparkles(60, B, (3, 9))),
        "yor": lambda: (c.roses(9, A, (30, 70, 40)), c.petals(30, (180, 10, 30)), c.sparkles(20, B, (2, 5))),
        "anya": lambda: (c.sparkles(70, A, (3, 10)), c.bubbles(14, B)),
        "hinata": lambda: (c.blob(W * 0.6, H * 0.45, 260, 200, A, 80), c.rings(W * 0.62, H * 0.5, 6, A, 30, 3, 10),
                           c.petals(40, (220, 210, 255))),
        "nami": lambda: (c.waves(5, (90, 180, 255), 18, H * 0.6), c.moon(W * 0.7, H * 0.3, 55, A), c.embers(40, B)),
        "robin": lambda: (c.roses(10, A), c.petals(30, (190, 150, 255))),
        "mitsuri": lambda: (c.hearts(18, A), c.ribbon(B, H * 0.5, 22), c.sparkles(30, WHITE, (2, 5))),
        "shinobu": lambda: (c.smoke(5, (90, 60, 140)), c.butterflies(12, A, B), c.sparkles(30, WHITE, (2, 5))),
        "frieren": lambda: (c.magic_circle(W * 0.62, H * 0.48, 170, A), c.petals(40, (240, 240, 230)),
                            c.sparkles(40, B, (2, 6))),
        "asuna": lambda: (c.blob(W * 0.6, H * 0.5, 260, 200, A, 100), c.slashes(4, (255, 240, 220), -15),
                          c.sparkles(40, WHITE, (2, 6))),
        "kurumi": lambda: (c.clock(W * 0.62, H * 0.48, 150, B), c.roses(4, A), c.petals(25, A)),
        "violet": lambda: (c.envelopes(10, B), c.sparkles(50, B, (2, 7)), c.smoke(4, A)),
        "miku": lambda: (c.notes(18, A), c.ribbon(A, H * 0.35, 18), c.ribbon(B, H * 0.65, 14), c.sparkles(30, WHITE, (2, 5))),
        # ---- aesthetic ----
        "frutiger_aero": lambda: (c.blob(W * 0.6, H * 0.3, 300, 160, (120, 220, 255), 120), c.bubbles(26, (200, 245, 255)),
                                  c.waves(3, (130, 255, 170), 12, H * 0.78, 4)),
        "vaporwave": lambda: (c.moon(W * 0.6, H * 0.42, 90, B), c.grid(A)),
        "synthwave": lambda: (c.moon(W * 0.6, H * 0.45, 100, B), c.grid(A, H * 0.58)),
        "cyberpunk": lambda: (c.grid(B), c.bolts(2, A, WHITE), c.embers(60, A)),
        "lofi": lambda: (c.moon(W * 0.72, H * 0.3, 50, (255, 225, 190), crescent=True), c.sparkles(70, WHITE, (1, 4)),
                         c.smoke(4, B)),
        "sakura": lambda: (c.petals(90, A), c.sparkles(20, WHITE, (2, 5))),
        "aurora": lambda: (c.ribbon(A, H * 0.3, 60), c.ribbon(B, H * 0.45, 40), c.sparkles(60, WHITE, (1, 3))),
        "sunset": lambda: (c.moon(W * 0.6, H * 0.7, 120, A), c.waves(4, B, 8, H * 0.78, 3)),
        "ocean": lambda: (c.waves(6, A, 20, H * 0.45), c.bubbles(16, B)),
        "coquette": lambda: (c.hearts(16, A), c.ribbon(WHITE, H * 0.5, 14), c.sparkles(30, WHITE, (2, 5))),
        "cottagecore": lambda: (c.petals(50, B), c.petals(30, A, (14, 30))),
    }
    fn = recipes.get(t)
    if fn is None:
        c.smoke(6, A)
        c.smoke(4, B)
        c.sparkles(40, WHITE, (1, 4))
    else:
        fn()
    # gentle vignette so it melts into the panel
    vig = Image.new("L", (W, H), 0)
    ImageDraw.Draw(vig).ellipse((-W * 0.25, -H * 0.4, W * 1.25, H * 1.4), fill=255)
    vig = vig.filter(ImageFilter.GaussianBlur(70))
    dark = Image.new("RGBA", (W, H), rgba(mix(c.T, (0, 0, 0), 0.4), 255))
    return Image.composite(c.img, dark, vig)


ART_AESTHETIC = {"frutiger_aero", "vaporwave", "synthwave", "cyberpunk", "lofi", "sakura", "aurora",
                 "sunset", "ocean", "coquette", "cottagecore"}


def has_art(t):
    if t["id"].startswith("u_"):
        return os.path.exists(config.theme_image_path(t["id"]))
    return t["cat"] != "Aesthetic" or t["id"] in ART_AESTHETIC


def generated_path(t):
    return os.path.join(GEN_DIR, f"{t['id']}_v{GEN_VERSION}.png")


def generate(t):
    """Return path to the generated art for a theme (created once, then cached)."""
    path = generated_path(t)
    if not os.path.exists(path):
        img = compose(Ctx(t, seed=sum(map(ord, t["id"])))).convert("RGB")
        img.save(path)
    return path


def source_path(t):
    """Upload themes use the user's picture; built-in themes always use their own generated art."""
    if t["id"].startswith("u_"):
        user = config.theme_image_path(t["id"])
        return (user, True) if os.path.exists(user) else (None, False)
    if has_art(t):
        return generate(t), False
    return None, False


# ---------- colour matching / blending ----------
def gradient_map(im, t):
    """Map image luminance onto the theme palette: shadows -> tint, mids -> accent, highs -> accent2."""
    g = ImageOps.autocontrast(ImageOps.grayscale(im), cutoff=1)
    T, A, B = rgb(t["tint"]), rgb(t["accent"]), rgb(t["accent2"])
    stops = [(0, mix(T, (0, 0, 0), 0.3)), (0.5, A), (0.85, mix(B, (255, 255, 255), 0.25)), (1, (255, 255, 255))]
    luts = [[], [], []]
    for v in range(256):
        x = v / 255
        c = stops[-1][1]
        for (x0, c0), (x1, c1) in zip(stops, stops[1:]):
            if x <= x1:
                c = mix(c0, c1, (x - x0) / (x1 - x0))
                break
        for i in range(3):
            luts[i].append(c[i])
    return Image.merge("RGB", [g.point(luts[i]) for i in range(3)])


def cover(im, w, h, focus_y=0.3):
    s = max(w / im.width, h / im.height)
    im = im.resize((max(w, int(im.width * s + 0.5)), max(h, int(im.height * s + 0.5))), Image.LANCZOS)
    x = (im.width - w) // 2
    y = int((im.height - h) * focus_y)
    return im.crop((x, y, x + w, y + h))


def blend_picture(im, t, amount):
    """Colour-match a picture to the theme + soft bloom."""
    base = im.convert("RGB")
    out = Image.blend(base, gradient_map(base, t), amount) if amount > 0 else base
    bloom = out.filter(ImageFilter.GaussianBlur(max(4, out.height // 18)))
    return Image.blend(out, ImageChops.screen(out, bloom), 0.35)


def panel_picture(t, W, H, opacity, amount):
    """RGBA image W x H with the theme picture on the right, blended and faded into the panel."""
    path, is_user = source_path(t)
    if not path:
        return None
    aw = int(W * 0.64)
    pic = cover(Image.open(path).convert("RGB"), aw, H, 0.25 if is_user else 0.5)
    pic = blend_picture(pic, t, amount if is_user else min(amount, 0.2))
    hx = h_fade(aw, H).point(lambda v: int(255 * min(1.0, (v / 255) / 0.55) ** 1.6))     # fade in from left
    vy = Image.linear_gradient("L").resize((aw, H)).point(                               # soften bottom
        lambda v: int(255 * (1 - 0.55 * max(0.0, (v / 255 - 0.6) / 0.4))))
    pic.putalpha(ImageChops.multiply(hx, vy).point(lambda v: int(v * opacity)))
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.alpha_composite(pic, (W - aw, 0))
    return out


def thumb_picture(t, w, h, amount):
    path, is_user = source_path(t)
    if not path:
        return None
    pic = cover(Image.open(path).convert("RGB"), w, h, 0.25 if is_user else 0.5)
    return blend_picture(pic, t, amount) if is_user else pic


def palette_from(im):
    """Pick accent, accent2 and a dark glass tint (hex) from a picture so the panel matches it."""
    import colorsys
    px = list(im.convert("RGB").resize((48, 48)).getdata())

    def hsv(c):
        return colorsys.rgb_to_hsv(*(v / 255 for v in c))

    scored = sorted(px, key=lambda c: (lambda h: h[1] * h[2])(hsv(c)), reverse=True)
    a = scored[0]
    ha = hsv(a)[0]
    b = next((c for c in scored[1:200] if min(abs(hsv(c)[0] - ha), 1 - abs(hsv(c)[0] - ha)) > 0.11), None)
    avg = tuple(sum(c[i] for c in px) // len(px) for i in range(3))

    def vivid(c, smin=0.45, vmin=0.8):
        h, s, v = hsv(c)
        r, g, bb = colorsys.hsv_to_rgb(h, max(s, smin) if s > 0.08 else s, max(v, vmin))
        return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(bb * 255))

    h, s, v = hsv(avg)
    tr, tg, tb = colorsys.hsv_to_rgb(h, min(1.0, s * 1.2), 0.11)
    accent = vivid(a)
    accent2 = vivid(b) if b else vivid(tuple(min(255, int(x * 0.6 + 255 * 0.4)) for x in a), 0.2, 0.9)
    return accent, accent2, "#%02x%02x%02x" % (int(tr * 255), int(tg * 255), int(tb * 255))


def to_png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()
