"""Windows' built-in text recognition (Windows.Media.Ocr): offline, about a second per printed page.

Used for scanned *printed* pages; handwriting it can't read is left for the local vision model (Gemma), which is
far slower. Images are handed to one PowerShell process per batch, so there's no per-page start-up cost.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

SCRIPT = r"""
param([string]$list, [string]$out)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and
  $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$results = @()
foreach ($img in (Get-Content -LiteralPath $list -Encoding UTF8)) {
  if (-not $img) { continue }
  try {
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($img)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $lines = @($res.Lines | ForEach-Object { $_.Text })
    $results += ,@{ text = ($lines -join "`n") }
    $stream.Dispose()
  } catch { $results += ,@{ text = $null } }
}
ConvertTo-Json -InputObject @($results) -Compress -Depth 3 | Out-File -LiteralPath $out -Encoding UTF8
"""

_available = None
WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*[A-Za-z]|[A-Za-z]")


def _run(paths, timeout):
    with tempfile.TemporaryDirectory() as d:
        script, lst, out = (os.path.join(d, n) for n in ("ocr.ps1", "list.txt", "out.json"))
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(SCRIPT)
        with open(lst, "w", encoding="utf-8") as f:
            f.write("\n".join(paths))
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script,
                        "-list", lst, "-out", out], capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        with open(out, encoding="utf-8-sig") as f:
            data = json.load(f)
    return [x.get("text") if isinstance(x, dict) else None for x in data]


def available():
    """True on Windows when the built-in recogniser works (checked once)."""
    global _available
    if _available is None:
        if sys.platform != "win32":
            _available = False
        else:
            try:
                _run([], timeout=60)
                _available = True
            except Exception:
                _available = False
    return _available


def read_images(paths, timeout=900):
    """Text for each image path (None where it couldn't be read)."""
    if not paths:
        return []
    try:
        out = _run(paths, timeout)
    except Exception:
        return [None] * len(paths)
    return out + [None] * (len(paths) - len(out))


def looks_printed(text):
    """True when the recogniser produced real running text (a printed page), not the scattered fragments it
    produces for handwriting, diagrams or photos."""
    if not text:
        return False
    tokens = text.split()
    words = [t for t in tokens if WORD.fullmatch(t.strip(".,;:!?()[]\"'“”‘’-–—"))]
    if len(words) < 25:
        return False
    real = [w for w in words if len(w.strip(".,;:!?()[]\"'“”‘’-–—")) >= 3]
    return len(words) / len(tokens) >= 0.7 and len(real) / len(words) >= 0.55
