"""Settings storage for Pixel Notch (%APPDATA%\\PixelNotch\\settings.json)."""
import io
import json
import os
import urllib.request

from PIL import Image

APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "PixelNotch")
THEME_DIR = os.path.join(APP_DIR, "themes")
WALL_DIR = os.path.join(APP_DIR, "wallpapers")
SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")
os.makedirs(THEME_DIR, exist_ok=True)
os.makedirs(WALL_DIR, exist_ok=True)

DEFAULTS = {
    "theme": "default",
    "open_mode": "click",      # "click" | "hover"
    "glass": 0.62,             # tint strength over the blurred background (0 = clear, 1 = solid)
    "art_opacity": 0.6,        # theme picture opacity in the panel
    "play_video": True,        # animate video themes in the panel
    "art_blend": 0.25,         # how strongly uploaded pictures/videos are recoloured to their palette
    "wallpaper": "",           # "" off | "shader:<id>" | "upload:<id>"
    "wp_fps": 30,
    "ly_size": 1.0,            # Live Lyrics: text size multiplier
    "ly_color": "",            # Live Lyrics: accent colour "#rrggbb", "" = taken from the album cover
    "ly_bright": 1.0,          # Live Lyrics: background brightness
    "ly_clock": True,          # Live Lyrics: show the clock
    "ly_offset": 0.0,          # Live Lyrics: seconds to shift lyrics (+ = earlier)
    "wp_speed": 1.0,
    "wp_pause_fullscreen": True,
    "wp_pause_battery": False,
    "wp_theme_colors": True,   # colour built-in live wallpapers with the notch theme
    "wp_uploads": [],          # [{"id": "w_...", "name": "...", "file": "w_....mp4", "kind": "video"|"image"}]
    "note_secs": 5.5,
    "clock24": False,
    "notifications": True,
    "song_pop": True,
    "show_dock": True,
    "album_colors": True,      # tint equalizer/progress from album art
    "close_delay": 1.0,        # seconds after the mouse leaves before the panel closes
    "dock_on": True,           # macOS-style glass dock at the bottom of the screen
    "dock_size": 52,           # icon size in px
    "dock_magnify": True,
    "dock_mag": 1.7,           # hover magnification
    "dock_autohide": False,
    "dock_smart": True,        # step aside when the active window overlaps the dock
    "dock_glass": 0.45,        # bar tint strength
    "dock_blur": False,        # live blur behind the bar (hides the dock from screen recordings)
    "dock_apps": [],
    "video_small": True,       # loop the theme's video inside the closed notch too
    "video_volume": 0.8,       # notch video player volume
    "tb_hide": False,          # hide the Windows taskbar (restored on quit)           # [{"id": "<Start Menu AppID or path>", "name": "..."}]; filled on first run
}


class Settings(dict):
    def __init__(self):
        super().__init__(DEFAULTS)
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                self.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def save(self):
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(self), f, indent=2)
        os.replace(tmp, SETTINGS_FILE)


def theme_image_path(theme_id):
    return os.path.join(THEME_DIR, f"{theme_id}.png")


def save_theme_image(theme_id, data=None, pil=None):
    """Store an image (bytes or PIL image) as the picture for a theme. Returns True on success."""
    try:
        im = pil if pil is not None else Image.open(io.BytesIO(data))
        im = im.convert("RGBA")
        im.thumbnail((1200, 1200))
        im.save(theme_image_path(theme_id))
        return True
    except Exception:
        return False


def download_image(url, limit=15 * 1024 * 1024):
    """Fetch one image the user dropped/pasted as a link."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 PixelNotch"})
    with urllib.request.urlopen(req, timeout=12) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("image too large")
    Image.open(io.BytesIO(data)).verify()
    return data
