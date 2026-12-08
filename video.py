"""Video themes for Pixel Notch.

A dropped clip (mp4 / webm / mov / mkv / gif ...) is processed once with ffmpeg:
first 12 s, 20 fps, cropped to the panel's picture area, colour-matched to the theme,
and given a seamless loop (the last 0.5 s cross-fades into the start).
The frames are stored as JPEGs in one pack file, so playback is just "show next frame".

Files in %APPDATA%\\PixelNotch\\themes\\:
  <id>.vpack      magic b"PNV1" + repeated [uint32 length][jpeg bytes]
  <id>.vmeta.json {"src": "<id>_src.mp4", "blend": 0.45, "fps": 20, "n": 230, "w": 500, "h": 310}
  <id>_src.<ext>  copy of the original clip (used to re-process when colour match changes)
"""
import collections
import io
import json
import os
import shutil
import struct
import subprocess

from PIL import Image, ImageChops

import art
import config

VIDEO_EXT = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".gif", ".wmv"}
FPS = 20
MAX_SECS = 12
FW, FH = 500, 310          # frame size (panel picture area at ~1.4x)
LOOP_XFADE = 10            # frames cross-faded for a seamless loop
MAGIC = b"PNV1"


def is_video(path):
    return os.path.splitext(path)[1].lower() in VIDEO_EXT


def ffmpeg_exe():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def pack_path(tid):
    return os.path.join(config.THEME_DIR, f"{tid}.vpack")


def meta_path(tid):
    return os.path.join(config.THEME_DIR, f"{tid}.vmeta.json")


def has_video(tid):
    return os.path.exists(pack_path(tid)) and os.path.exists(meta_path(tid))


def read_meta(tid):
    try:
        with open(meta_path(tid), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def remove(tid):
    meta = read_meta(tid)
    paths = [pack_path(tid), meta_path(tid)]
    if meta and meta.get("src"):
        paths.append(os.path.join(config.THEME_DIR, meta["src"]))
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


def _encode(im):
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=84)
    return buf.getvalue()


def _grade(im, t, blend):
    return Image.blend(im, art.gradient_map(im, t), blend) if blend > 0 else im


def process(t, src, blend, progress=None):
    """Decode src with ffmpeg and write the frame pack for theme t. Returns frame count."""
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("ffmpeg not found")
    vf = (f"fps={FPS},scale={FW}:{FH}:force_original_aspect_ratio=increase:flags=lanczos,"
          f"crop={FW}:{FH}")
    cmd = [exe, "-v", "error", "-i", src, "-t", str(MAX_SECS), "-vf", vf, "-an",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    size = FW * FH * 3
    total = FPS * MAX_SECS
    head, tail, out = [], collections.deque(maxlen=LOOP_XFADE), []
    i = 0
    while True:
        raw = proc.stdout.read(size)
        if len(raw) < size:
            break
        im = _grade(Image.frombytes("RGB", (FW, FH), raw), t, blend)
        if len(head) < LOOP_XFADE:
            head.append(im)
        else:
            if len(tail) == LOOP_XFADE:
                out.append(_encode(tail[0]))
            tail.append(im)
        i += 1
        if progress and i % 5 == 0:
            progress(min(0.99, i / total))
    proc.wait()
    if i == 0:
        raise RuntimeError("no frames decoded")
    if len(out) >= LOOP_XFADE:         # seamless loop: fade the end into the (dropped) start
        for k, f in enumerate(tail):
            out.append(_encode(Image.blend(f, head[k], (k + 1) / (LOOP_XFADE + 1))))
    else:                              # very short clip: keep everything as is
        out = [_encode(f) for f in head] + [_encode(f) for f in tail]
    tmp = pack_path(t["id"]) + ".tmp"
    with open(tmp, "wb") as f:
        f.write(MAGIC)
        for b in out:
            f.write(struct.pack("<I", len(b)))
            f.write(b)
    os.replace(tmp, pack_path(t["id"]))
    meta = read_meta(t["id"]) or {}
    meta.update({"blend": blend, "fps": FPS, "n": len(out), "w": FW, "h": FH})
    with open(meta_path(t["id"]), "w", encoding="utf-8") as f:
        json.dump(meta, f)
    if progress:
        progress(1.0)
    return len(out)


def import_video(t, path, blend, progress=None):
    """Copy the clip into the themes folder and process it."""
    tid = t["id"]
    old = read_meta(tid)
    ext = os.path.splitext(path)[1].lower()
    name = f"{tid}_src{ext}"
    dst = os.path.join(config.THEME_DIR, name)
    if os.path.abspath(path) != os.path.abspath(dst):
        if old and old.get("src") and old["src"] != name:
            try:
                os.remove(os.path.join(config.THEME_DIR, old["src"]))
            except OSError:
                pass
        shutil.copyfile(path, dst)
    with open(meta_path(tid), "w", encoding="utf-8") as f:
        json.dump({"src": name}, f)
    return process(t, dst, blend, progress)


def reprocess(t, blend, progress=None):
    meta = read_meta(t["id"])
    if not meta or not meta.get("src"):
        return 0
    return process(t, os.path.join(config.THEME_DIR, meta["src"]), blend, progress)


def load_frames(tid):
    """Return (fps, [jpeg bytes]) or None."""
    try:
        with open(pack_path(tid), "rb") as f:
            data = f.read()
    except OSError:
        return None
    if data[:4] != MAGIC:
        return None
    frames, pos = [], 4
    while pos + 4 <= len(data):
        (n,) = struct.unpack_from("<I", data, pos)
        pos += 4
        frames.append(data[pos:pos + n])
        pos += n
    meta = read_meta(tid) or {}
    return meta.get("fps", FPS), frames


def grab_frame(path, at=1.0):
    """One RGB frame from a video file (PIL), or None."""
    exe = ffmpeg_exe()
    if not exe:
        return None
    for ss in (at, 0):
        cmd = [exe, "-v", "error", "-ss", str(ss), "-i", path, "-frames:v", "1", "-vf", "scale=480:-2",
               "-f", "image2pipe", "-vcodec", "png", "-"]
        try:
            out = subprocess.run(cmd, capture_output=True, timeout=20,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            if out:
                return Image.open(io.BytesIO(out)).convert("RGB")
        except Exception:
            pass
    return None


def first_frame(tid):
    lf = load_frames(tid)
    if not lf or not lf[1]:
        return None
    return Image.open(io.BytesIO(lf[1][0])).convert("RGB")


def fade_mask(w, h, opacity):
    """Same fade as art.panel_picture: in from the left, softer at the bottom (RGBA, alpha only)."""
    hx = art.h_fade(w, h).point(lambda v: int(255 * min(1.0, (v / 255) / 0.55) ** 1.6))
    vy = Image.linear_gradient("L").resize((w, h)).point(
        lambda v: int(255 * (1 - 0.55 * max(0.0, (v / 255 - 0.6) / 0.4))))
    m = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    m.putalpha(ImageChops.multiply(hx, vy).point(lambda v: int(v * opacity)))
    return m
