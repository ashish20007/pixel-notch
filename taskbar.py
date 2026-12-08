"""Windows taskbar controls for Pixel Notch.

  (Transparent / blur styles were tried: Windows 11 build 26xxx ignores SetWindowCompositionAttribute on
   the XAML taskbar, so they are not offered.)
  hide  : hide the taskbar completely (the dock replaces it); restored on quit
  auto-hide and icon alignment are Windows' own settings, read from / written to the system directly.
"""
import ctypes
import winreg
from ctypes import wintypes

from PySide6.QtCore import QObject, QTimer

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32

ADV_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"


def tray_windows():
    out = []
    h = user32.FindWindowW("Shell_TrayWnd", None)
    if h:
        out.append(h)
    prev = 0
    while True:
        prev = user32.FindWindowExW(None, prev, "Shell_SecondaryTrayWnd", None)
        if not prev:
            break
        out.append(prev)
    return out


# ---------- auto-hide (SHAppBarMessage) ----------
class APPBARDATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uCallbackMessage", wintypes.UINT),
                ("uEdge", wintypes.UINT), ("rc", wintypes.RECT), ("lParam", wintypes.LPARAM)]


ABM_GETSTATE, ABM_SETSTATE, ABS_AUTOHIDE, ABS_ALWAYSONTOP = 4, 10, 1, 2
shell32.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(APPBARDATA)]
shell32.SHAppBarMessage.restype = ctypes.c_size_t


def get_autohide():
    abd = APPBARDATA(ctypes.sizeof(APPBARDATA))
    return bool(shell32.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(abd)) & ABS_AUTOHIDE)


def set_autohide(on):
    abd = APPBARDATA(ctypes.sizeof(APPBARDATA))
    abd.hWnd = user32.FindWindowW("Shell_TrayWnd", None)
    abd.lParam = ABS_AUTOHIDE if on else ABS_ALWAYSONTOP
    shell32.SHAppBarMessage(ABM_SETSTATE, ctypes.byref(abd))


# ---------- alignment (registry, Windows 11) ----------
def get_align():
    """'center' or 'left'."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ADV_KEY) as k:
            return "left" if winreg.QueryValueEx(k, "TaskbarAl")[0] == 0 else "center"
    except OSError:
        return "center"


def set_align(where):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ADV_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "TaskbarAl", 0, winreg.REG_DWORD, 0 if where == "left" else 1)
    except OSError:
        return False
    res = ctypes.c_size_t()
    user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "TraySettings", 0x0002, 1000, ctypes.byref(res))
    return True


# ---------- manager ----------
class Taskbar(QObject):
    """Applies tb_hide from settings and keeps the taskbar hidden while it is on."""

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.hidden_by_us = False
        self.autohide_before = None
        self.timer = QTimer(self, interval=400, timeout=self.keep)
        self.apply()

    def apply(self):
        hide = bool(self.cfg["tb_hide"])
        if hide and not self.hidden_by_us:
            self.autohide_before = get_autohide()
            set_autohide(True)               # frees the screen space the taskbar reserves
            self.hidden_by_us = True
            self.keep()
            self.timer.start()
        elif not hide and self.hidden_by_us:
            self.timer.stop()
            self.show_bar()

    def show_bar(self):
        for h in tray_windows():
            user32.ShowWindow(h, 5)          # SW_SHOW
        if self.autohide_before is not None:
            set_autohide(self.autohide_before)
        self.hidden_by_us = False

    def keep(self):
        for h in tray_windows():
            if user32.IsWindowVisible(h):
                user32.ShowWindow(h, 0)      # SW_HIDE

    def shutdown(self):
        self.timer.stop()
        if self.hidden_by_us:
            self.show_bar()
