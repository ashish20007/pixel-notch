# Pixel Notch

A Dynamic-Island-style notch for Windows 10/11, with a glass dock, live wallpapers and synced lyrics. Written in Python with Qt (PySide6).

## Features

- **Notch** at the top centre of the screen: clock, battery, and an equalizer while music plays.
- **Click to open**: album art, track info, progress bar, media controls, date, battery, CPU and RAM.
- **Scroll** on the notch to change the system volume.
- **Notification banners**: a phone-style pop for every Windows notification (chat apps, mail, and so on).
- **Song pop** when the track changes, with colours taken from the album art.
- **Glass panel**: blurred, see-through, tinted by one of 60 built-in themes, or by your own picture or video.
- **Live Lyrics**: time-synced lyrics from [LRCLIB](https://lrclib.net) (free, no key). Only the song title and artist are sent.
- **Live wallpapers**: shader wallpapers or your own video/image, paused in fullscreen apps or on battery if you choose.
- **Dock**: a macOS-style glass dock with magnification, auto-hide and smart step-aside.
- **Gestures**: drag the notch up to hide it; drag down from the top-centre edge to bring it back.
- Right-click menu: Settings, Do not disturb, Quit.

## Install

**Option 1: download the exe.** Get `PixelNotch.exe` from [Releases](../../releases) and run it. No Python needed.

**Option 2: run from source** (Python 3.10+):

```powershell
git clone https://github.com/ashish20007/pixel-notch
cd pixel-notch
pip install -r requirements.txt
pythonw notch.pyw
```

`run_notch.bat` starts it without a console window.

To show notification banners, Windows asks once for notification access. Allow it.

## Build the exe

```powershell
pip install pyinstaller
pyinstaller PixelNotch.spec
```

The exe is written to `dist/PixelNotch.exe`.

## Settings

Settings are stored in `%APPDATA%\PixelNotch\settings.json`. Your theme pictures and wallpapers live next to it. Delete that folder to reset everything.

## Privacy

Pixel Notch runs fully on your PC. It makes network requests only to:
- LRCLIB, to fetch lyrics (song title and artist only), when Live Lyrics is on;
- an image link you paste or drop into Settings yourself.

## Contributing

Issues and pull requests are welcome. Please describe your Windows version when reporting a bug.

## License

MIT. See [LICENSE](LICENSE).
