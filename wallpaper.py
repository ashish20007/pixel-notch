"""Live wallpaper engine for Pixel Notch.

Puts an OpenGL window behind the desktop icons (the same WorkerW / Progman layer other
live-wallpaper apps use) on every monitor and draws either:
  * a built-in GPU shader wallpaper, coloured with the current notch theme, or
  * a looping video (decoded by ffmpeg, shared by all monitors).
Pauses automatically while a fullscreen app/game is in front (and optionally on battery).
"""
import ctypes
import ctypes.wintypes as wt
import os
import shutil
import subprocess
import threading
import time

import psutil
from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QSurfaceFormat
from PySide6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram, QOpenGLVertexArrayObject
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QWidget

import config
import musicwall

user32 = ctypes.windll.user32
GL_TRIANGLES = 0x0004
GL_COLOR_BUFFER_BIT = 0x4000

# ---------------------------------------------------------------- shaders
VERT = """#version 130
void main() {
    vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

HEAD = """#version 130
uniform float iTime;
uniform vec2 iRes;
uniform vec3 uA;
uniform vec3 uB;
uniform vec3 uT;
out vec4 fragColor;
float hash(vec2 p) { vec3 p3 = fract(vec3(p.xyx) * 0.1031); p3 += dot(p3, p3.yzx + 33.33); return fract((p3.x + p3.y) * p3.z); }
float hash1(float n) { n = fract(n * 0.1031); n *= n + 33.33; n *= n + n; return fract(n); }
float noise(vec2 p) {
    vec2 i = floor(p), f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(mix(hash(i), hash(i + vec2(1, 0)), u.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), u.x), u.y);
}
float fbm(vec2 p) { float v = 0.0, a = 0.5; for (int i = 0; i < 5; i++) { v += a * noise(p); p *= 2.02; a *= 0.5; } return v; }
float stars(vec2 frag, float density) {
    vec2 g = floor(frag / 2.0);
    float h = hash(g);
    return step(1.0 - density, h) * (0.55 + 0.45 * sin(iTime * 2.5 + h * 60.0));
}
"""

SHADERS = {
    "aurora": ("Aurora Borealis", """
void main() {
    vec2 uv = gl_FragCoord.xy / iRes;
    float t = iTime * 0.12;
    vec3 col = mix(uT * 0.9 + 0.02, vec3(0.0), uv.y * 0.9);
    col += stars(gl_FragCoord.xy, 0.0025) * uv.y * 0.9;
    for (int i = 0; i < 3; i++) {
        float fi = float(i);
        float y = 0.5 + 0.11 * fi + 0.07 * sin(uv.x * 3.0 + t * 2.0 + fi * 2.0) + 0.12 * fbm(vec2(uv.x * 1.6 + t, fi * 3.1 + t * 0.4));
        float d = uv.y - y;
        float a = exp(-max(d, 0.0) * 5.0) * exp(-max(-d, 0.0) * 45.0);
        a *= 0.35 + 0.65 * fbm(vec2(uv.x * 14.0 + fi * 7.0, t * 3.0));
        col += mix(uA, uB, fi / 2.0) * a * 1.1;
    }
    float hill = 0.10 + 0.035 * sin(uv.x * 9.0) + 0.02 * sin(uv.x * 23.0 + 1.0);
    col = mix(col, uT * 0.12, smoothstep(hill + 0.003, hill - 0.003, uv.y));
    fragColor = vec4(col, 1.0);
}"""),
    "synthwave": ("Synthwave Sunset", """
void main() {
    vec2 uv = (gl_FragCoord.xy - 0.5 * iRes) / iRes.y;
    float hz = -0.08;
    vec3 col;
    if (uv.y > hz) {
        col = mix(uB * 0.45, uT * 0.4 + 0.02, clamp((uv.y - hz) * 1.8, 0.0, 1.0));
        col += stars(gl_FragCoord.xy, 0.002) * smoothstep(0.1, 0.4, uv.y);
        vec2 sp = uv - vec2(0.0, 0.17);
        float r = length(sp);
        float cut = sp.y < 0.0 ? step(0.5, fract(sp.y * 26.0 - iTime * 0.4)) : 1.0;
        vec3 sunc = mix(uB, uA, clamp((sp.y + 0.25) / 0.5, 0.0, 1.0));
        col = mix(col, sunc, smoothstep(0.262, 0.255, r) * cut);
        col += sunc * 0.35 * exp(-r * 4.5);
    } else {
        float d = hz - uv.y;
        float z = 0.25 / d;
        float x = uv.x * z;
        float gz = abs(fract(z - iTime * 0.9) - 0.5);
        float gx = abs(fract(x * 1.5) - 0.5);
        float lz = 1.0 - smoothstep(0.0, fwidth(z) * 1.5, gz);
        float lx = 1.0 - smoothstep(0.0, fwidth(x * 1.5) * 1.5, gx);
        col = uT * 0.25 + uA * max(lx, lz) * (0.4 + 0.6 * exp(-d * 1.5));
        col += uB * 0.5 * exp(-d * 22.0);
    }
    fragColor = vec4(col, 1.0);
}"""),
    "warp": ("Starfield Warp", """
void main() {
    vec2 uv = (gl_FragCoord.xy - 0.5 * iRes) / iRes.y;
    vec3 col = uT * 0.25;
    for (int L = 0; L < 6; L++) {
        float fl = float(L);
        float z = fract(fl / 6.0 + iTime * 0.06);
        float scale = mix(28.0, 0.6, z);
        vec2 p = uv * scale + fl * 17.3;
        vec2 id = floor(p);
        vec2 f = fract(p) - 0.5;
        float h = hash(id + fl);
        vec2 off = vec2(hash(id + 3.1), hash(id + 7.7)) - 0.5;
        float d = length(f - off * 0.7);
        float fade = smoothstep(0.0, 0.25, z) * smoothstep(1.0, 0.85, z);
        float s = smoothstep(0.06, 0.0, d) + 0.25 * smoothstep(0.25, 0.0, d);
        col += mix(uA, uB, h) * s * fade * step(0.55, h) * 1.4;
    }
    col += uA * 0.12 * exp(-length(uv) * 3.0);
    fragColor = vec4(col, 1.0);
}"""),
    "neon_waves": ("Neon Waves", """
void main() {
    vec2 uv = gl_FragCoord.xy / iRes;
    float t = iTime * 0.5;
    vec3 col = mix(uT * 0.5, vec3(0.0), uv.y);
    for (int i = 0; i < 7; i++) {
        float fi = float(i);
        float y = 0.5 + 0.18 * sin(uv.x * (2.0 + fi * 0.35) + t * (1.0 + fi * 0.15) + fi)
                      * sin(uv.x * 1.3 - t * 0.6 + fi * 0.7);
        float d = abs(uv.y - y);
        col += mix(uA, uB, fi / 6.0) * (0.0028 / (d + 0.002)) * 0.55;
    }
    fragColor = vec4(min(col, vec3(1.2)), 1.0);
}"""),
    "silk": ("Liquid Silk", """
void main() {
    vec2 uv = gl_FragCoord.xy / iRes.y;
    float t = iTime * 0.25;
    float v = sin(uv.x * 2.4 + t) + sin(uv.y * 3.1 - t * 1.3) + sin((uv.x + uv.y) * 2.2 + t * 0.7)
            + sin(length(uv - vec2(0.9, 0.5)) * 5.0 - t);
    vec3 c = mix(uA, uB, 0.5 + 0.5 * sin(v * 1.1));
    float shade = 0.5 + 0.5 * cos(v * 1.7);
    vec3 col = mix(uT * 0.6, c, 0.25 + 0.6 * shade * shade);
    col += 0.18 * pow(max(0.0, sin(v * 3.0)), 18.0);
    fragColor = vec4(col, 1.0);
}"""),
    "nebula": ("Cosmic Nebula", """
void main() {
    vec2 uv = (gl_FragCoord.xy - 0.5 * iRes) / iRes.y;
    float t = iTime * 0.03;
    vec2 p = uv * 2.2;
    vec2 q = vec2(fbm(p + t), fbm(p + vec2(5.2, 1.3) - t));
    float n = fbm(p + 2.5 * q + t * 2.0);
    vec3 col = uT * 0.2;
    col = mix(col, uA, clamp(n * n * 1.8, 0.0, 1.0));
    col = mix(col, uB, clamp(length(q) * n * 0.9, 0.0, 1.0) * 0.8);
    col *= 0.35 + 0.9 * n;
    col += stars(gl_FragCoord.xy, 0.003) * 0.9;
    fragColor = vec4(col, 1.0);
}"""),
    "digital_rain": ("Digital Rain", """
void main() {
    vec2 g = gl_FragCoord.xy;
    float cw = 16.0;
    float cid = floor(g.x / cw);
    float speed = 0.35 + hash(vec2(cid, 1.0)) * 0.9;
    float y = g.y / iRes.y;
    float head = fract(-iTime * speed * 0.25 + hash(vec2(cid, 7.0)));
    float trail = fract(y - head);
    float len = 0.25 + 0.4 * hash(vec2(cid, 3.0));
    float inten = trail < len ? pow(1.0 - trail / len, 2.5) : 0.0;
    float cell = floor(g.y / cw);
    vec2 sub = floor(fract(g / cw) * 4.0);
    float flick = floor(iTime * (4.0 + 8.0 * hash(vec2(cid, cell))));
    float glyph = step(0.45, hash(sub + vec2(cid * 4.0, cell * 4.0 + flick)));
    vec2 f = fract(g / cw);
    glyph *= step(0.12, f.x) * step(f.x, 0.88) * step(0.08, f.y) * step(f.y, 0.92);
    vec3 col = uT * 0.15 + uA * inten * glyph;
    col += vec3(0.85) * glyph * smoothstep(0.03, 0.0, trail) * step(trail, len);
    fragColor = vec4(col, 1.0);
}"""),
    "lava": ("Lava Lamp", """
void main() {
    vec2 uv = gl_FragCoord.xy / iRes.y;
    float ar = iRes.x / iRes.y;
    float f = 0.0;
    for (int i = 0; i < 8; i++) {
        float fi = float(i);
        vec2 c = vec2(ar * (0.15 + 0.7 * hash1(fi * 3.1)) + 0.12 * sin(iTime * 0.21 + fi * 1.7),
                      0.5 + 0.42 * sin(iTime * (0.11 + 0.05 * hash1(fi)) + fi * 2.3));
        float r = 0.07 + 0.08 * hash1(fi * 7.3);
        f += r * r / dot(uv - c, uv - c);
    }
    vec3 blob = mix(uA, uB, clamp(uv.y, 0.0, 1.0));
    vec3 col = mix(uT * 0.35, blob, smoothstep(0.95, 1.05, f));
    col += blob * 0.25 * smoothstep(0.3, 1.0, f) * (1.0 - smoothstep(0.95, 1.05, f));
    fragColor = vec4(col, 1.0);
}"""),
    "fireflies": ("Fireflies Bokeh", """
void main() {
    vec2 uv = gl_FragCoord.xy / iRes.y;
    float ar = iRes.x / iRes.y;
    vec3 col = mix(uT * 0.5, vec3(0.0), gl_FragCoord.y / iRes.y * 0.8);
    for (int i = 0; i < 45; i++) {
        float fi = float(i);
        vec2 pos = vec2(hash1(fi) * ar, hash1(fi + 11.0));
        pos += vec2(sin(iTime * 0.25 + fi), cos(iTime * 0.18 + fi * 1.7)) * 0.08;
        float r = 0.008 + 0.045 * hash1(fi + 23.0);
        float d = length(uv - pos);
        float tw = 0.5 + 0.5 * sin(iTime * (0.8 + hash1(fi)) + fi);
        col += mix(uA, uB, hash1(fi + 5.0)) * (smoothstep(r, r * 0.55, d) * 0.45 + 0.1 * exp(-d / r)) * tw;
    }
    fragColor = vec4(col, 1.0);
}"""),
    "caustics": ("Ocean Caustics", """
void main() {
    vec2 uv = gl_FragCoord.xy / iRes.y;
    float time = iTime * 0.35 + 23.0;
    vec2 p = mod(uv * 6.28318 * 1.4, 6.28318) - 250.0;
    vec2 i = p;
    float c = 1.0;
    float inten = 0.005;
    for (int n = 0; n < 5; n++) {
        float t = time * (1.0 - (3.5 / float(n + 1)));
        i = p + vec2(cos(t - i.x) + sin(t + i.y), sin(t - i.y) + cos(t + i.x));
        c += 1.0 / length(vec2(p.x / (sin(i.x + t) / inten), p.y / (cos(i.y + t) / inten)));
    }
    c /= 5.0;
    c = 1.17 - pow(c, 1.4);
    float v = pow(abs(c), 8.0);
    vec3 col = mix(uT * 0.7, uA * 0.55, 0.5 + 0.5 * (gl_FragCoord.y / iRes.y)) + uB * clamp(v, 0.0, 1.0);
    fragColor = vec4(col, 1.0);
}"""),
    "petals": ("Sakura Drift", """
void main() {
    vec2 uv = gl_FragCoord.xy / iRes.y;
    vec3 col = mix(uT * 0.8, vec3(0.0), gl_FragCoord.y / iRes.y * 0.7);
    col += uA * 0.12 * exp(-length(uv - vec2(iRes.x / iRes.y * 0.7, 0.8)) * 2.0);
    for (int L = 0; L < 3; L++) {
        float fl = float(L);
        vec2 p = uv * (5.0 + fl * 3.0);
        p.y += iTime * (0.35 + fl * 0.15);
        p.x += sin(p.y * 0.6 + fl * 2.0 + iTime * 0.3) * 0.6;
        vec2 id = floor(p);
        vec2 f = fract(p) - 0.5;
        float h = hash(id + fl * 9.0);
        if (h > 0.55) {
            f -= (vec2(hash(id + 1.3), hash(id + 2.7)) - 0.5) * 0.4;
            float a = iTime * (0.5 + h) + h * 6.28;
            f = mat2(cos(a), -sin(a), sin(a), cos(a)) * f;
            float d = length(f * vec2(1.0, 2.0) + vec2(0.0, 0.04));
            float petal = smoothstep(0.24, 0.17, d);
            col = mix(col, mix(uA, uB, h) * (0.6 + 0.2 * fl), petal * (0.55 + 0.2 * fl));
        }
    }
    fragColor = vec4(col, 1.0);
}"""),
}


def theme_colors(t):
    def c(h):
        q = QColor(h)
        return (q.redF(), q.greenF(), q.blueF())
    a, b, tint = c(t["accent"]), c(t["accent2"]), c(t["tint"])
    if t["id"] == "default":
        a, b, tint = (0.19, 0.82, 0.35), (0.04, 0.52, 1.0), (0.02, 0.03, 0.06)
    return a, b, tint


# ---------------------------------------------------------------- desktop layer
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def desktop_parent():
    """Return the window to parent wallpapers into (behind icons). Handles 24H2+ and older shells."""
    progman = user32.FindWindowW("Progman", None)
    res = ctypes.c_size_t()
    user32.SendMessageTimeoutW(progman, 0x052C, 0xD, 0x1, 0, 1000, ctypes.byref(res))
    user32.SendMessageTimeoutW(progman, 0x052C, 0, 0, 0, 1000, ctypes.byref(res))
    # Windows 11 24H2+: WorkerW lives inside Progman, icons (SHELLDLL_DefView) are a sibling above it
    worker = user32.FindWindowExW(progman, 0, "WorkerW", None)
    if worker:
        return worker
    found = []

    def cb(hwnd, _lp):
        if user32.FindWindowExW(hwnd, 0, "SHELLDLL_DefView", None):
            w = user32.FindWindowExW(0, hwnd, "WorkerW", None)
            if w:
                found.append(w)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found[0] if found else progman


MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)


def monitors():
    """Physical-pixel rects of all monitors."""
    out = []

    def cb(_h, _dc, rc, _lp):
        r = rc.contents
        out.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    user32.EnumDisplayMonitors(0, 0, MONITORENUMPROC(cb), 0)
    return out


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


def fullscreen_app_active():
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    cls = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, cls, 64)
    if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        return False
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
    m = mi.rcMonitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


def refresh_static_wallpaper():
    """Make Windows repaint its normal wallpaper (clears the last live frame)."""
    buf = ctypes.create_unicode_buffer(520)
    user32.SystemParametersInfoW(0x0073, 520, buf, 0)          # SPI_GETDESKWALLPAPER
    user32.SystemParametersInfoW(0x0014, 0, buf, 0x02)         # SPI_SETDESKWALLPAPER, SPIF_SENDCHANGE


_lively = {"v": False, "busy": False}


def lively_cached():
    """Non-blocking: last known answer; refreshes in a background thread (a process scan takes ~25 ms,
    which would make the notch stutter if done on the UI thread)."""
    if not _lively["busy"]:
        _lively["busy"] = True

        def work():
            try:
                _lively["v"] = lively_running()
            finally:
                _lively["busy"] = False
        threading.Thread(target=work, daemon=True).start()
    return _lively["v"]


def lively_running():
    for p in psutil.process_iter(["name"]):
        n = (p.info.get("name") or "").lower()
        if n in ("lively.exe", "wallpaper64.exe", "wallpaper32.exe"):
            return True
    return False


# ---------------------------------------------------------------- video source
def ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


class VideoSource:
    """Decodes a video in a loop (real-time paced) and keeps the latest frame."""

    def __init__(self, path, w, h):
        self.w, self.h = w, h
        self.frame = None
        self.seq = 0
        self.proc = None
        self.alive = True
        exe = ffmpeg_exe()
        if not exe or not os.path.exists(path):
            return
        vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
        cmd = [exe, "-v", "error", "-stream_loop", "-1", "-re", "-i", path, "-vf", vf, "-an",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        size = self.w * self.h * 3
        while self.alive and self.proc:
            raw = self.proc.stdout.read(size)
            if len(raw) < size:
                break
            self.frame = raw
            self.seq += 1

    def pause(self, on):
        if not self.proc:
            return
        try:
            p = psutil.Process(self.proc.pid)
            p.suspend() if on else p.resume()
        except Exception:
            pass

    def stop(self):
        self.alive = False
        if self.proc:
            try:
                self.proc.kill()
            except Exception:
                pass
            self.proc = None


# ---------------------------------------------------------------- render view
class WallView(QOpenGLWidget):
    def __init__(self, mgr, rect=None, offscreen=False):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.mgr = mgr
        self.rect_px = rect
        self.prog = None
        self.prog_id = None
        self.vao = None
        self.t0 = time.perf_counter()
        self.time_override = None
        self.offscreen = offscreen
        self.src = None              # preview: (kind, arg) instead of the manager's source
        self.music_state = None      # preview: demo song
        self.video = None            # preview: own VideoSource
        self.image = None            # preview: own QImage

    def initializeGL(self):
        self.vao = QOpenGLVertexArrayObject(self)
        self.vao.create()

    def build(self, sid):
        if self.prog_id == sid:
            return self.prog
        self.prog_id = sid
        prog = QOpenGLShaderProgram(self)
        ok = prog.addShaderFromSourceCode(QOpenGLShader.Vertex, VERT)
        ok = ok and prog.addShaderFromSourceCode(QOpenGLShader.Fragment, HEAD + SHADERS[sid][1])
        ok = ok and prog.link()
        if not ok:
            self.mgr.last_error = prog.log()
            prog = None
        self.prog = prog
        return prog

    def paintGL(self):
        f = self.context().functions()
        kind, arg = self.src or self.mgr.source
        dpr = self.devicePixelRatioF()
        W, H = int(self.width() * dpr), int(self.height() * dpr)
        if kind == "shader" and arg in SHADERS:
            prog = self.build(arg)
            if prog is None:
                return
            t = self.time_override if self.time_override is not None else \
                (time.perf_counter() - self.t0) * self.mgr.cfg["wp_speed"] + 30.0
            a, b, tint = self.mgr.colors()
            f.glViewport(0, 0, W, H)
            prog.bind()
            prog.setUniformValue1f("iTime", float(t))
            prog.setUniformValue("iRes", float(W), float(H))
            prog.setUniformValue("uA", *a)
            prog.setUniformValue("uB", *b)
            prog.setUniformValue("uT", *tint)
            self.vao.bind()
            f.glDrawArrays(GL_TRIANGLES, 0, 3)
            self.vao.release()
            prog.release()
        elif kind == "image" and (self.image or self.mgr.image) is not None                 and not (self.image or self.mgr.image).isNull():
            # slow Ken Burns drift so a still picture feels alive
            img = self.image or self.mgr.image
            t = (time.perf_counter() - self.t0) * self.mgr.cfg["wp_speed"] * 0.04
            z = 1.08 + 0.05 * (0.5 + 0.5 * __import__("math").sin(t))
            vw, vh = self.width(), self.height()
            s = max(vw / img.width(), vh / img.height()) * z
            dw, dh = img.width() * s, img.height() * s
            ox = (vw - dw) / 2 + (dw - vw) / 2 * 0.8 * __import__("math").sin(t * 0.7)
            oy = (vh - dh) / 2 + (dh - vh) / 2 * 0.8 * __import__("math").cos(t * 0.5)
            p = QPainter(self)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(QRect(int(ox), int(oy), int(dw), int(dh)), img)
            p.end()
        elif kind == "music":
            p = QPainter(self)
            musicwall.paint(p, self.width(), self.height(), self.music_state or self.mgr.music, arg, bool(self.mgr.cfg.get("clock24")))
            p.end()
        elif kind == "video" and (self.video or self.mgr.video) and (self.video or self.mgr.video).frame:
            v = self.video or self.mgr.video
            img = QImage(v.frame, v.w, v.h, v.w * 3, QImage.Format_RGB888)
            p = QPainter(self)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(QRect(0, 0, self.width(), self.height()), img)
            p.end()
        else:
            f.glClearColor(0, 0, 0, 1)
            f.glClear(GL_COLOR_BUFFER_BIT)

    def attach(self, parent_hwnd, vx, vy):
        x, y, w, h = self.rect_px
        hwnd = int(self.winId())
        user32.SetParent(hwnd, parent_hwnd)
        # Windows 11 24H2+/26xxx composes the desktop with DirectComposition: a child of Progman/WorkerW
        # only shows above the static wallpaper when it is a layered window (same trick Lively uses).
        ex = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, ex | 0x00080000)                 # WS_EX_LAYERED
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, 0x02)             # LWA_ALPHA, opaque
        user32.MoveWindow(hwnd, x - vx, y - vy, w, h, True)
        user32.ShowWindow(hwnd, 5)


class DeskView(QWidget):
    """Plain (raster) window that lives in the desktop layer. Windows 11 26xxx will not show a GL window
    there, so everything is painted with QPainter; shaders render offscreen in a hidden WallView."""

    def __init__(self, mgr, rect):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.mgr = mgr
        self.rect_px = rect
        self.gl = None
        self.t0 = time.perf_counter()

    def paintEvent(self, _e):
        kind, arg = self.mgr.source
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        W, H = self.width(), self.height()
        if kind == "music":
            musicwall.paint(p, W, H, self.mgr.music, arg, bool(self.mgr.cfg.get("clock24")))
        elif kind == "video" and self.mgr.video and self.mgr.video.frame:
            v = self.mgr.video
            p.drawImage(QRect(0, 0, W, H), QImage(v.frame, v.w, v.h, v.w * 3, QImage.Format_RGB888))
        elif kind == "image" and self.mgr.image is not None and not self.mgr.image.isNull():
            import math
            img = self.mgr.image
            t = (time.perf_counter() - self.t0) * self.mgr.cfg["wp_speed"] * 0.04
            z = 1.08 + 0.05 * (0.5 + 0.5 * math.sin(t))
            s = max(W / img.width(), H / img.height()) * z
            dw, dh = img.width() * s, img.height() * s
            ox = (W - dw) / 2 + (dw - W) / 2 * 0.8 * math.sin(t * 0.7)
            oy = (H - dh) / 2 + (dh - H) / 2 * 0.8 * math.cos(t * 0.5)
            p.drawImage(QRect(int(ox), int(oy), int(dw), int(dh)), img)
        elif kind == "shader":
            if self.gl is None:
                self.gl = WallView(self.mgr, offscreen=True)
                self.gl.resize(max(64, W // 2), max(64, H // 2))   # half res, upscaled: shaders are soft anyway
                self.gl.move(-20000, -20000)
                self.gl.show()
            p.drawImage(QRect(0, 0, W, H), self.gl.grabFramebuffer())
        else:
            p.fillRect(0, 0, W, H, QColor(0, 0, 0))
        p.end()

    def closeEvent(self, e):
        for w in (self.gl,):
            if w is not None:
                w.close()
                w.deleteLater()
        super().closeEvent(e)

    attach = WallView.attach


# ---------------------------------------------------------------- manager
class WallpaperManager:
    def __init__(self, cfg, theme_fn):
        self.cfg = cfg
        self.theme_fn = theme_fn
        self.views = []
        self.video = None
        self.source = ("off", None)
        self.image = None
        self.paused = False
        self.last_error = ""
        self.media_fn = None          # set by the notch: () -> (media dict, live position)
        self.music = musicwall.MusicState()
        self.timer = QTimer()
        self.timer.timeout.connect(self.frame)
        self.watch = QTimer(interval=1000)
        self.watch.timeout.connect(self.check_pause)
        self.watch.timeout.connect(self.heal)
        self.parent_h = 0
        self.lively_was = False
        self.heal_n = 0
        self.painted_at = 0.0
        fmt = QSurfaceFormat.defaultFormat()
        fmt.setSwapInterval(0)
        QSurfaceFormat.setDefaultFormat(fmt)

    def colors(self):
        if not self.cfg["wp_theme_colors"]:
            return theme_colors({"id": "default", "accent": "#000", "accent2": "#000", "tint": "#000"})
        return theme_colors(self.theme_fn())

    def upload(self, uid):
        for u in self.cfg.get("wp_uploads", []):
            if u["id"] == uid:
                path = os.path.join(config.WALL_DIR, u["file"])
                return (u.get("kind", "video"), path) if os.path.exists(path) else None
        return None

    def parse(self):
        wp = self.cfg.get("wallpaper") or ""
        if wp.startswith("shader:") and wp[7:] in SHADERS:
            return "shader", wp[7:]
        if wp.startswith("music:") and wp[6:] in musicwall.STYLES:
            return "music", wp[6:]
        if wp.startswith("upload:"):
            up = self.upload(wp[7:])
            if up:
                return up
        return "off", None

    def apply(self):
        """(Re)start according to settings."""
        src = self.parse()
        if src == self.source and self.views:
            return
        self.stop(refresh=src[0] == "off")
        self.source = src
        if src[0] == "off":
            return
        parent = desktop_parent()
        self.parent_h = parent
        self.lively_was = lively_cached()
        vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
        mons = monitors()
        if src[0] == "video":
            mw = max(m[2] for m in mons)
            mh = max(m[3] for m in mons)
            s = min(1.0, 1920 / max(mw, 1))            # decode at <= 1080p width, GPU scales up
            self.video = VideoSource(src[1], int(mw * s) // 2 * 2, int(mh * s) // 2 * 2)
        if src[0] == "image":
            self.image = QImage(src[1])
        for m in mons:
            v = DeskView(self, m)
            v.resize(200, 200)
            v.show()
            v.attach(parent, vx, vy)
            self.views.append(v)
        fps = 60 if src[0] == "music" else self.cfg["wp_fps"]      # lyrics scroll needs 60 to look smooth
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.start(int(1000 / max(5, fps)))
        self.watch.start()

    def frame(self):
        if self.paused:
            return
        if self.source[0] == "music":
            c = self.cfg
            musicwall.OPT.update(size=c["ly_size"], color=c["ly_color"], bright=c["ly_bright"],
                                 clock=c["ly_clock"], offset=c["ly_offset"])
        if self.source[0] == "music" and self.media_fn:
            try:
                self.music.update(*self.media_fn())
            except Exception:
                pass
            # repaint only as often as the picture actually changes: full-screen raster frames are costly and
            # run on the same thread as the notch (60 fps during line changes / scrolling, a few fps when still)
            now = time.perf_counter()
            fps = musicwall.need_fps(self.source[1], self.music, now)
            if now - self.painted_at < 1.0 / fps - 0.004:
                return
            self.painted_at = now
        for v in self.views:
            v.update()

    def heal(self):
        """Re-attach when the desktop layer changes under us (Lively / Wallpaper Engine quit, Explorer restart)."""
        if not self.views:
            return
        bad = not user32.IsWindow(self.parent_h) or any(
            user32.GetAncestor(int(v.winId()), 1) != self.parent_h for v in self.views)   # GA_PARENT
            # (GetParent returns 0 for our WS_POPUP window even inside WorkerW -> restarted every second)
        self.heal_n += 1
        if self.heal_n % 3 == 0:
            lv = lively_cached()
            if self.lively_was and not lv:
                bad = True
            self.lively_was = lv
        if bad:
            self.restart()

    def restart(self):
        self.source = None
        self.apply()

    def check_pause(self):
        want = False
        if self.cfg["wp_pause_fullscreen"] and fullscreen_app_active():
            want = True
        if self.cfg["wp_pause_battery"]:
            b = psutil.sensors_battery()
            if b and not b.power_plugged:
                want = True
        if want != self.paused:
            self.paused = want
            if self.video:
                self.video.pause(want)

    def stop(self, refresh=True):
        self.timer.stop()
        self.watch.stop()
        if self.video:
            self.video.stop()
            self.video = None
        for v in self.views:
            v.close()
            v.deleteLater()
        had = bool(self.views)
        self.views = []
        self.image = None
        self.source = ("off", None)
        if had and refresh:
            refresh_static_wallpaper()


def render_thumbnail(mgr, sid, w=352, h=216):
    """Render one shader frame to a QImage (for the settings gallery)."""
    v = WallView(mgr, offscreen=True)
    old = mgr.source
    mgr.source = ("shader", sid)
    v.time_override = 42.0
    v.resize(w, h)
    v.move(-10000, -10000)
    v.show()
    img = v.grabFramebuffer()
    v.close()
    v.deleteLater()
    mgr.source = old
    return img


# ---------------------------------------------------------------- user uploads (shared by settings + library)
# cfg["wp_uploads"] = [{"id": "w_1733330000000", "name": "Rain", "file": "w_1733330000000.mp4", "kind": "video"|"image"}]
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def add_upload(cfg, path, name):
    """Copy a video/picture into WALL_DIR and register it. Returns the new upload dict or None."""
    import video
    ext = os.path.splitext(path)[1].lower()
    kind = "video" if video.is_video(path) else "image"
    if kind == "image" and ext not in IMAGE_EXT:
        return None
    uid = f"w_{int(time.time() * 1000)}"
    shutil.copyfile(path, os.path.join(config.WALL_DIR, uid + ext))
    u = {"id": uid, "name": name[:28] or "My wallpaper", "file": uid + ext, "kind": kind}
    cfg["wp_uploads"] = list(cfg.get("wp_uploads", [])) + [u]
    cfg.save()
    return u


def rename_upload(cfg, uid, name):
    cfg["wp_uploads"] = [dict(x, name=name.strip()[:28]) if x["id"] == uid else x for x in cfg.get("wp_uploads", [])]
    cfg.save()


def delete_upload(cfg, uid):
    """Built-ins are not uploads, so they can never reach here."""
    u = next((x for x in cfg.get("wp_uploads", []) if x["id"] == uid), None)
    if not u:
        return
    if cfg["wallpaper"] == "upload:" + uid:
        cfg["wallpaper"] = ""
    cfg["wp_uploads"] = [x for x in cfg["wp_uploads"] if x["id"] != uid]
    cfg.save()
    try:
        os.remove(os.path.join(config.WALL_DIR, u["file"]))
    except OSError:
        pass


def upload_picture(u):
    """PIL picture for an upload's thumbnail, or None."""
    path = os.path.join(config.WALL_DIR, u["file"])
    try:
        if u.get("kind") == "image":
            from PIL import Image
            return Image.open(path).convert("RGB")
        import video
        return video.grab_frame(path)
    except Exception:
        return None


def label(cfg, value):
    """Human name of a wallpaper setting value."""
    if not value:
        return "Off"
    if value.startswith("shader:"):
        return SHADERS.get(value[7:], ("?",))[0]
    if value.startswith("music:"):
        return musicwall.STYLES.get(value[6:], "Music")
    u = next((x for x in cfg.get("wp_uploads", []) if x["id"] == value[7:]), None)
    return u["name"] if u else "?"
