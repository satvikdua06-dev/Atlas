# Building the File Atlas installer

The installed app needs no Python and no LM Studio. It ships its own AI engine (llama.cpp) and speech engine
(whisper.cpp), and downloads the AI models on first start, after the person agrees.

1. **Engines** (not in git; put them here once):
   - `tools/llama/`: from `llama-<build>-bin-win-vulkan-x64.zip`
     ([llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases)): `llama-server.exe`,
     `llama-server-impl.dll`, `llama-common.dll`, `llama.dll`, `mtmd.dll`, `libomp.dll` and all `ggml*.dll`.
     The Vulkan build runs on NVIDIA, AMD and Intel graphics, and on the CPU when there is no usable GPU.
   - `tools/whisper/`: from `whisper-bin-x64.zip` ([whisper.cpp releases](https://github.com/ggml-org/whisper.cpp/releases)):
     `whisper-server.exe`, `whisper.dll`, `SDL2.dll` and all `ggml*.dll`.
2. **App:** use a clean virtual environment, so unrelated libraries don't end up in the build:
   ```
   python -m venv buildenv
   buildenv\Scripts\python -m pip install -r requirements.txt pyinstaller
   buildenv\Scripts\python -m PyInstaller --noconfirm FileAtlas.spec
   ```
   This gives you `dist\FileAtlas\FileAtlas.exe` (about 310 MB, mostly the engines).
3. **Installer:** with [Inno Setup](https://jrsoftware.org/isinfo.php) 7, run `ISCC packaging\FileAtlas.iss`. This
   gives you `dist\FileAtlas-Setup.exe` (about 100 MB).

The model files, their sizes and their SHA-256 checksums are listed in `atlas/modelstore.py`.

**Where the installed app keeps things:**

| What | Where |
|---|---|
| Program | `%LOCALAPPDATA%\Programs\FileAtlas` (no admin needed) |
| Settings, index, log and models | `%LOCALAPPDATA%\FileAtlas` |

**Uninstalling** asks whether to delete that data too; the default is to keep it.

The installer isn't code-signed, so Windows SmartScreen shows "Windows protected your PC" the first time. Click
**More info → Run anyway**.
