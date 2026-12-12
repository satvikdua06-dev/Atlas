# PyInstaller build of the File Atlas desktop app:  pyinstaller FileAtlas.spec
# Needs tools/llama (llama.cpp llama-server, Vulkan build) and tools/whisper (whisper.cpp whisper-server) first;
# see packaging/README.md.
from pathlib import Path

root = Path(SPECPATH)
datas = [(str(root / "web"), "web"), (str(root / "atlas" / "headings.json"), "atlas"),
         (str(root / "tools" / "llama"), "tools/llama"), (str(root / "tools" / "whisper"), "tools/whisper")]

a = Analysis([str(root / "app.py")], pathex=[str(root)], datas=datas,
             hiddenimports=["webview.platforms.edgechromium", "clr"],
             excludes=["tkinter", "matplotlib", "pytest", "IPython"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="FileAtlas", icon=str(root / "web" / "icon.ico"),
          console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="FileAtlas", upx=False)
