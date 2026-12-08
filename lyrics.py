"""Synced lyrics for the music wallpaper.

Called by wallpaper.WallpaperManager (music source) when the playing track changes.
Lyrics come from LRCLIB (https://lrclib.net, free, no key). Only the song title,
artist and duration are sent. Results are cached in %APPDATA%\\PixelNotch\\lyrics\\
as JSON: {"lines": [[seconds, "text"], ...], "synced": true|false}.
"""
import hashlib
import json
import os
import re
import threading
import urllib.parse
import urllib.request

import config

LYR_DIR = os.path.join(config.APP_DIR, "lyrics")
os.makedirs(LYR_DIR, exist_ok=True)
API = "https://lrclib.net/api/"
UA = "PixelNotch/1.0 (desktop lyrics wallpaper)"
_TS = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")


def clean_title(title):
    """'Song (Official Video) [4K]' -> 'Song' for a better match."""
    t = re.sub(r"[\(\[][^\)\]]*(official|video|lyric|audio|visualizer|4k|hd|remaster|from|feat|ft\.)[^\)\]]*[\)\]]",
               "", title or "", flags=re.I)
    t = re.split(r"\s+-\s+(?:from|feat\b|ft\.)", t, flags=re.I)[0]      # 'Song - From "Film"'
    return t.split(" | ")[0].strip(" -")


def parse_lrc(text):
    out = []
    for raw in (text or "").splitlines():
        stamps = _TS.findall(raw)
        line = _TS.sub("", raw).strip()
        for m, s in stamps:
            out.append((int(m) * 60 + float(s), line))
    out.sort(key=lambda x: x[0])
    return out


def _cache_path(artist, title):
    h = hashlib.sha1(f"{artist}|{title}".lower().encode("utf-8")).hexdigest()[:16]
    return os.path.join(LYR_DIR, h + ".json")


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def _fetch(artist, title, dur):
    q = {"artist_name": artist, "track_name": title}
    if dur:
        q["duration"] = int(round(dur))
    rec = None
    try:
        rec = _get(API + "get?" + urllib.parse.urlencode(q))
    except Exception:
        try:                                            # fuzzy search fallback
            res = _get(API + "search?" + urllib.parse.urlencode({"q": f"{artist} {title}".strip()}))
            res = [r for r in res if r.get("syncedLyrics")] or res
            rec = res[0] if res else None
        except Exception:
            rec = None
    if not rec:
        return {"lines": [], "synced": False}
    if rec.get("syncedLyrics"):
        return {"lines": parse_lrc(rec["syncedLyrics"]), "synced": True}
    plain = [l.strip() for l in (rec.get("plainLyrics") or "").splitlines() if l.strip()]
    return {"lines": [(0.0, l) for l in plain], "synced": False}


class Lyrics:
    """Fetches lyrics in the background; `lines` is [(t, text)] once ready."""

    def __init__(self):
        self.key = None
        self.lines = []
        self.synced = False
        self.loading = False

    def want(self, artist, title, dur):
        title = clean_title(title)
        key = (artist or "", title)
        if key == self.key or not title:
            return
        self.key, self.lines, self.synced = key, [], False
        path = _cache_path(*key)
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    d = json.load(f)
                self.lines, self.synced = [tuple(x) for x in d["lines"]], d["synced"]
                return
            except (OSError, ValueError, KeyError):
                pass
        self.loading = True

        def work():
            d = _fetch(key[0], key[1], dur)
            if self.key == key:
                self.lines, self.synced = d["lines"], d["synced"]
                self.loading = False
            if d["lines"]:
                try:
                    with open(path, "w", encoding="utf-8") as f:
                        json.dump(d, f)
                except OSError:
                    pass

        threading.Thread(target=work, daemon=True).start()

    def at(self, pos):
        """(index, line, progress 0..1 to the next line) for playback position pos."""
        if not self.lines or not self.synced:
            return -1, "", 0.0
        i = -1
        for k, (t, _l) in enumerate(self.lines):
            if t <= pos + 0.15:
                i = k
            else:
                break
        if i < 0:
            return -1, "", 0.0
        t0 = self.lines[i][0]
        t1 = self.lines[i + 1][0] if i + 1 < len(self.lines) else t0 + 5
        return i, self.lines[i][1], max(0.0, min(1.0, (pos - t0) / max(0.3, t1 - t0)))
