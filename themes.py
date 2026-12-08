"""Theme catalogue for Pixel Notch.

Each theme = colours for the glass panel. Anime themes are colour palettes inspired by the
character; the user adds their own picture per theme (drag from browser / paste / file),
saved in %APPDATA%\\PixelNotch\\themes\\<id>.png.

Fields: id, name, category, accent, accent2, tint (glass tint, kept dark so white text reads).
"""

import json
import os
import time

import config

AESTHETIC, MALE, FEMALE, UPLOADS = "Aesthetic", "Anime ♂", "Anime ♀", "My Uploads"


def T(id_, name, cat, accent, accent2, tint):
    return {"id": id_, "name": name, "cat": cat, "accent": accent,
            "accent2": accent2, "tint": tint}


THEMES = [
    # ---- aesthetic / currently viral ----
    T("default", "Midnight (Default)", AESTHETIC, "#30d158", "#0a84ff", "#000000"),
    T("liquid_glass", "Liquid Glass", AESTHETIC, "#ffffff", "#9fd8ff", "#1a1f2b"),
    T("frutiger_aero", "Frutiger Aero", AESTHETIC, "#5ee7ff", "#7dff9a", "#0b2a3a"),
    T("y2k_chrome", "Y2K Chrome", AESTHETIC, "#e0e6ff", "#ff7cf5", "#1b1b26"),
    T("vaporwave", "Vaporwave", AESTHETIC, "#ff71ce", "#01cdfe", "#1d0b2e"),
    T("synthwave", "Synthwave '84", AESTHETIC, "#ff3c78", "#ffb800", "#1a0826"),
    T("cyberpunk", "Cyberpunk Neon", AESTHETIC, "#fcee0a", "#00f0ff", "#0d0d14"),
    T("lofi", "Lofi Night", AESTHETIC, "#ffb38a", "#8a7dff", "#141225"),
    T("dark_academia", "Dark Academia", AESTHETIC, "#c9a227", "#8b5a2b", "#1a130c"),
    T("cottagecore", "Cottagecore", AESTHETIC, "#b8d8a0", "#f4c2c2", "#1a2116"),
    T("coquette", "Coquette Bows", AESTHETIC, "#ffb6c8", "#ffffff", "#2a1520"),
    T("brat", "Brat Green", AESTHETIC, "#8ace00", "#c6ff3d", "#0f1405"),
    T("mocha", "Mocha Mousse", AESTHETIC, "#c49a7a", "#e8cdb5", "#1e1510"),
    T("matcha", "Matcha Latte", AESTHETIC, "#9bc47a", "#f1e6c8", "#141c10"),
    T("clean_girl", "Clean Girl", AESTHETIC, "#f2d7c9", "#d9b8a3", "#1d1916"),
    T("sakura", "Sakura Blossom", AESTHETIC, "#ffb7c5", "#ff7aa2", "#22121a"),
    T("aurora", "Aurora", AESTHETIC, "#42f5b3", "#a855f7", "#07141a"),
    T("sunset", "Golden Sunset", AESTHETIC, "#ff8a3d", "#ff3d77", "#200f0c"),
    T("ocean", "Deep Ocean", AESTHETIC, "#38bdf8", "#22d3ee", "#04121f"),
    T("mono", "Monochrome", AESTHETIC, "#ffffff", "#8e8e93", "#0a0a0a"),

    # ---- anime male (20) ----
    T("gojo", "Gojo Satoru", MALE, "#6ec6ff", "#ffffff", "#07131f"),
    T("sukuna", "Ryomen Sukuna", MALE, "#ff2a3d", "#2b0a0a", "#160505"),
    T("itachi", "Itachi Uchiha", MALE, "#e1141e", "#5a0a2e", "#120408"),
    T("naruto", "Naruto Uzumaki", MALE, "#ff8c1a", "#ffd23f", "#1c1006"),
    T("sasuke", "Sasuke Uchiha", MALE, "#7b5cff", "#2f3bff", "#0c0a1c"),
    T("levi", "Levi Ackerman", MALE, "#9aa5a0", "#3f6b4f", "#0d110f"),
    T("eren", "Eren Yeager", MALE, "#5fb36b", "#8a5a3c", "#0f140e"),
    T("zoro", "Roronoa Zoro", MALE, "#3ddc84", "#0f6b3a", "#06140c"),
    T("luffy", "Monkey D. Luffy", MALE, "#ff3b30", "#ffd60a", "#1c0807"),
    T("tanjiro", "Tanjiro Kamado", MALE, "#1fb5a4", "#ff5a36", "#061514"),
    T("zenitsu", "Zenitsu Agatsuma", MALE, "#ffd400", "#ff8a00", "#1a1503"),
    T("rengoku", "Kyojuro Rengoku", MALE, "#ff6a00", "#ffd000", "#1f0c02"),
    T("killua", "Killua Zoldyck", MALE, "#9ad7ff", "#c0c6ff", "#0a1120"),
    T("goku", "Son Goku", MALE, "#ff8f1f", "#2f6bff", "#120c06"),
    T("vegeta", "Vegeta", MALE, "#2f6bff", "#ffd43b", "#060c1f"),
    T("light", "Light Yagami", MALE, "#d6001c", "#1d1d1d", "#120203"),
    T("kakashi", "Kakashi Hatake", MALE, "#b8c4d6", "#3a5a8c", "#0b0f17"),
    T("toji", "Toji Fushiguro", MALE, "#4d7c5a", "#1c2b22", "#070c09"),
    T("denji", "Denji (Chainsaw)", MALE, "#ff7a1a", "#e01e37", "#1a0a05"),
    T("ichigo", "Ichigo Kurosaki", MALE, "#ff7b00", "#3a3a3a", "#120a04"),

    # ---- anime female (20) ----
    T("makima", "Makima", FEMALE, "#e0533d", "#f2b25c", "#1c0a08"),
    T("power", "Power", FEMALE, "#ff2e63", "#ffb3c1", "#1f060c"),
    T("mikasa", "Mikasa Ackerman", FEMALE, "#c8102e", "#3b3b3b", "#130406"),
    T("nezuko", "Nezuko Kamado", FEMALE, "#ff8fb8", "#4caf50", "#1f0f16"),
    T("zero_two", "Zero Two", FEMALE, "#ff4f8b", "#e8112d", "#1f0710"),
    T("rem", "Rem", FEMALE, "#6aa8ff", "#c9e0ff", "#081323"),
    T("ram", "Ram", FEMALE, "#ff9ec7", "#ffd9e8", "#21101a"),
    T("marin", "Marin Kitagawa", FEMALE, "#ff6fae", "#ffe066", "#200c18"),
    T("yor", "Yor Forger", FEMALE, "#c1121f", "#ffd6e0", "#16050a"),
    T("anya", "Anya Forger", FEMALE, "#ffa6c9", "#7ed957", "#1f1018"),
    T("hinata", "Hinata Hyuga", FEMALE, "#b9a7ff", "#3d3b8e", "#110f22"),
    T("nami", "Nami", FEMALE, "#ff8c42", "#ffd166", "#1e0f05"),
    T("robin", "Nico Robin", FEMALE, "#8e5bd9", "#2b1a4a", "#100a1c"),
    T("mitsuri", "Mitsuri Kanroji", FEMALE, "#ff7ac6", "#8bdc65", "#1f0c18"),
    T("shinobu", "Shinobu Kocho", FEMALE, "#b892ff", "#3fd0c9", "#120e22"),
    T("frieren", "Frieren", FEMALE, "#9fe3d6", "#e8c872", "#0b1716"),
    T("asuna", "Asuna Yuuki", FEMALE, "#ff8a3d", "#ffffff", "#1d0f07"),
    T("kurumi", "Kurumi Tokisaki", FEMALE, "#e3122b", "#ffcc00", "#170306"),
    T("violet", "Violet Evergarden", FEMALE, "#4a7bd0", "#e2b84b", "#081020"),
    T("miku", "Hatsune Miku", FEMALE, "#39c5bb", "#ff6fae", "#061716"),
]

BY_ID = {t["id"]: t for t in THEMES}          # built-in themes: read-only
CATEGORIES = ["All", AESTHETIC, MALE, FEMALE, UPLOADS]

# ---------- user uploads (separate, editable) ----------
# %APPDATA%\PixelNotch\custom_themes.json:
#   [{"id": "u_1733330000000", "name": "My picture", "cat": "My Uploads",
#     "accent": "#ff6fae", "accent2": "#ffe066", "tint": "#200c18", "media": "image" | "video"}]
CUSTOM_FILE = os.path.join(config.APP_DIR, "custom_themes.json")
_cache = {"mtime": None, "list": [], "checked": 0.0}


def is_custom(tid):
    return isinstance(tid, str) and tid.startswith("u_")


def load_custom():
    now = time.time()
    if now - _cache["checked"] < 1.0:
        return _cache["list"]
    _cache["checked"] = now
    try:
        m = os.path.getmtime(CUSTOM_FILE)
    except OSError:
        _cache.update(mtime=None, list=[])
        return []
    if m != _cache["mtime"]:
        try:
            with open(CUSTOM_FILE, encoding="utf-8") as f:
                lst = [t for t in json.load(f) if is_custom(t.get("id"))]
        except (OSError, ValueError):
            lst = []
        for t in lst:
            t["cat"] = UPLOADS
        _cache.update(mtime=m, list=lst)
    return _cache["list"]


def _save_custom(lst):
    tmp = CUSTOM_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lst, f, indent=2)
    os.replace(tmp, CUSTOM_FILE)
    _cache["checked"] = 0.0


def all_themes():
    return THEMES + load_custom()


def get(tid):
    if tid in BY_ID:
        return BY_ID[tid]
    for t in load_custom():
        if t["id"] == tid:
            return t
    return BY_ID["default"]


def add_custom(name, accent, accent2, tint, media):
    t = {"id": f"u_{int(time.time() * 1000)}", "name": name[:28] or "My upload", "cat": UPLOADS,
         "accent": accent, "accent2": accent2, "tint": tint, "media": media}
    _cache["checked"] = 0.0
    _save_custom(list(load_custom()) + [t])
    return t


def update_custom(tid, **kw):
    _cache["checked"] = 0.0
    lst = list(load_custom())
    for t in lst:
        if t["id"] == tid:
            t.update({k: v for k, v in kw.items() if k in ("name", "accent", "accent2", "tint", "media")})
    _save_custom(lst)


def delete_custom(tid):
    if not is_custom(tid):
        return                          # built-ins can never be deleted
    _cache["checked"] = 0.0
    _save_custom([t for t in load_custom() if t["id"] != tid])
