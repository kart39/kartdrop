"""Package kart drop as a desktop app with PyInstaller.

Windows -> dist/kart drop.exe   (one file, no console window)
macOS   -> dist/kart drop.app   (must be built on a Mac)

Needs: pip install "telethon>=1.36,<2" cryptg pywebview pyinstaller pillow
(on a Mac, build_mac.command does all of this for you).
"""
import os
import sys

import PyInstaller.__main__
from PIL import Image

os.chdir(os.path.dirname(os.path.abspath(__file__)))
mac = sys.platform == "darwin"

if not mac:  # Windows wants an .ico; make it from the one source icon
    Image.open("icon.png").save("icon.ico", sizes=[
        (16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

args = [
    "desktop.py",
    "--name", "kart drop",
    "--windowed",                       # no terminal window
    "--noconfirm", "--clean",
    f"--add-data=static{os.pathsep}static",
    "--icon", "icon.png" if mac else "icon.ico",
    "--exclude-module", "tkinter",
]
if mac:
    args += ["--onedir", "--osx-bundle-identifier", "app.kartdrop.desktop"]
else:
    args += ["--onefile"]

PyInstaller.__main__.run(args)
out = os.path.abspath(os.path.join("dist", "kart drop.app" if mac else "kart drop.exe"))
print("\nXong! App nam o:", out)  # ASCII: some consoles can't print Vietnamese
