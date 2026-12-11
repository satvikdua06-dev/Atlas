"""Create the app icon and a "File Atlas" shortcut on the Desktop and in the Start menu (Windows).

  python make_shortcut.py
"""
import os
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ICON = BASE / "web" / "icon.ico"


def make_icon():
    """Draw a small 'network' mark: a hub with orbiting nodes, in the app's colours."""
    from PIL import Image, ImageDraw
    S = 256
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, S - 8, S - 8), radius=56, fill=(22, 26, 33, 255), outline=(38, 44, 55, 255), width=4)
    c = S / 2
    import math
    pts = [(c + 72 * math.cos(a), c + 72 * math.sin(a)) for a in [math.radians(-90 + i * 72) for i in range(5)]]
    for x, y in pts:
        d.line((c, c, x, y), fill=(110, 140, 255, 255), width=7)
    for i, (x, y) in enumerate(pts):
        a, b = pts[i], pts[(i + 1) % 5]
        d.line((*a, *b), fill=(70, 85, 130, 255), width=4)
    for x, y in pts:
        d.ellipse((x - 17, y - 17, x + 17, y + 17), fill=(125, 211, 168, 255))
    d.ellipse((c - 30, c - 30, c + 30, c + 30), fill=(110, 140, 255, 255))
    img.save(ICON, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def pythonw():
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return w if w.exists() else exe


def make_link(path):
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
        "$s.TargetPath=$env:TGT;$s.Arguments=$env:ARGS;$s.WorkingDirectory=$env:WD;"
        "$s.IconLocation=$env:ICO;$s.Description='File Atlas - offline map and search of your files';$s.Save()"
    )
    env = dict(os.environ, LNK=str(path), TGT=str(pythonw()), ARGS=f'"{BASE / "app.py"}"', WD=str(BASE), ICO=str(ICON))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, check=True)


def main():
    make_icon()
    print("icon:", ICON)
    if os.name != "nt":
        print("Shortcuts are only created on Windows; run  python app.py  elsewhere.")
        return
    home = Path.home()
    desktop = Path(os.environ.get("USERPROFILE", home)) / "Desktop"
    onedrive_desktop = Path(os.environ.get("OneDrive", "")) / "Desktop" if os.environ.get("OneDrive") else None
    if onedrive_desktop and onedrive_desktop.exists() and not desktop.exists():
        desktop = onedrive_desktop
    start = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    for folder in (desktop, start):
        link = folder / "File Atlas.lnk"
        make_link(link)
        print("shortcut:", link)


if __name__ == "__main__":
    main()
