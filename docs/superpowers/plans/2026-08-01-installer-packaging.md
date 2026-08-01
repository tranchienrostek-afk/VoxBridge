# Video Dubber Studio Installer Packaging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a single Windows installer (`VideoDubberStudioSetup.exe`) that installs the FastAPI dubbing backend (with Whisper + VieNeu-TTS models bundled) and silently force-installs the Chrome live-sync extension via registry policy — zero manual configuration for the end user.

**Architecture:** Three phases, run strictly in order. Phase 0 is a hard go/no-go gate: it manually proves that Chrome will force-install a self-hosted, non-Web-Store extension via `HKLM\SOFTWARE\Policies\Google\Chrome\ExtensionInstallForcelist` pointed at a local `file://` update manifest. Phase 1 bundles `app/` into a standalone PyInstaller onedir build with all ML models embedded. Phase 2 wraps everything (PyInstaller output, eSpeak NG, the packed extension, the registry write from Phase 0) into an Inno Setup installer.

**Tech Stack:** Python 3.11, PyInstaller, Inno Setup 6, OpenSSL (key generation), Chrome CLI (`--pack-extension`), Windows Registry / PowerShell, eSpeak NG MSI.

---

## Phase 0 — Chrome Registry Force-Install Gate (must pass before Phase 1/2)

Per `docs/superpowers/specs/2026-08-01-installer-packaging-design.md`, this is the highest-risk, least-certain part of the whole project. If Task 5's manual check fails, **stop and report back** — do not proceed to Phase 1/2, and do not quietly fall back to a manual "Load unpacked" flow (that was explicitly ruled out).

### Task 1: Pin a stable extension ID via a manifest `"key"`

**Files:**
- Create: `extension/udemy-live-sync/build/extension-key.pem` (private key — **do not commit**; add to `.gitignore`)
- Create: `extension/udemy-live-sync/build/generate_extension_id.py`
- Modify: `extension/udemy-live-sync/manifest.json`
- Modify: `.gitignore`

- [ ] **Step 1: Add the private key path to `.gitignore`**

Append to `C:\desktop_folder\udemy\.gitignore`:

```
extension/udemy-live-sync/build/*.pem
```

- [ ] **Step 2: Generate an RSA keypair for the extension**

Run (Git Bash, from repo root):

```bash
mkdir -p extension/udemy-live-sync/build
openssl genrsa -out extension/udemy-live-sync/build/extension-key.pem 2048
openssl rsa -in extension/udemy-live-sync/build/extension-key.pem -pubout -outform DER \
  | openssl base64 -A > extension/udemy-live-sync/build/extension-key-pub-base64.txt
```

Expected: two new files exist — `extension-key.pem` (private key, PEM) and `extension-key-pub-base64.txt` (single line of base64).

- [ ] **Step 3: Write the extension-ID computation script**

Create `extension/udemy-live-sync/build/generate_extension_id.py`:

```python
"""Compute a Chrome extension ID from a base64-encoded DER public key.

Chrome derives the extension ID by SHA-256-hashing the DER-encoded public
key, taking the first 16 bytes of the digest, and mapping each hex nibble
(0-15) to a letter a-p. This lets us know the extension's ID *before*
packing it, so the registry policy and update manifest can reference it.
"""
import base64
import hashlib
import sys


def compute_extension_id(pubkey_der_base64_path: str) -> str:
    with open(pubkey_der_base64_path, "r", encoding="utf-8") as f:
        b64 = f.read().strip()
    der = base64.b64decode(b64)
    digest = hashlib.sha256(der).digest()
    first16 = digest[:16]
    alphabet = "abcdefghijklmnop"
    chars = []
    for b in first16:
        chars.append(alphabet[b >> 4])
        chars.append(alphabet[b & 0x0F])
    return "".join(chars)


if __name__ == "__main__":
    print(compute_extension_id(sys.argv[1]))
```

- [ ] **Step 4: Run it and record the extension ID**

Run:

```bash
python extension/udemy-live-sync/build/generate_extension_id.py extension/udemy-live-sync/build/extension-key-pub-base64.txt
```

Expected: a single 32-character lowercase string using only letters `a`-`p` (e.g. `abcdefghijklmnopabcdefghijklmnop`). Save this value — it's referenced in Tasks 3 and 4 as `<EXTENSION_ID>`.

- [ ] **Step 5: Embed the public key in `manifest.json`**

Edit `extension/udemy-live-sync/manifest.json` — add a `"key"` field with the contents of `extension-key-pub-base64.txt` as the value (as a single-line string), right after `"manifest_version"`:

```json
{
  "manifest_version": 3,
  "key": "<paste contents of extension-key-pub-base64.txt here>",
  "name": "Udemy, YouTube & Facebook Live Sync Companion",
  ...
```

- [ ] **Step 6: Commit**

```bash
git add extension/udemy-live-sync/manifest.json extension/udemy-live-sync/build/generate_extension_id.py .gitignore
git commit -m "feat: pin stable Chrome extension ID via manifest key"
```

---

### Task 2: Pack the extension into a signed `.crx`

**Files:**
- Create: `extension/udemy-live-sync/build/pack_extension.ps1`

- [ ] **Step 1: Write the packing script**

Create `extension/udemy-live-sync/build/pack_extension.ps1`:

```powershell
# Packs extension/udemy-live-sync into a signed .crx using the pinned
# private key from Task 1. Requires Chrome installed at the default path.
$ChromeExe = "C:\Program Files\Google\Chrome\Application\chrome.exe"
$ExtensionDir = Resolve-Path "$PSScriptRoot\.."
$KeyPath = "$PSScriptRoot\extension-key.pem"

if (-not (Test-Path $ChromeExe)) {
    Write-Error "Chrome not found at $ChromeExe — edit the path in this script."
    exit 1
}
if (-not (Test-Path $KeyPath)) {
    Write-Error "Private key not found at $KeyPath — run Task 1 first."
    exit 1
}

& $ChromeExe "--pack-extension=$ExtensionDir" "--pack-extension-key=$KeyPath"
Start-Sleep -Seconds 2
Write-Output "Done. Expect udemy-live-sync.crx next to the extension folder."
```

- [ ] **Step 2: Run it**

Run (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File extension\udemy-live-sync\build\pack_extension.ps1
```

Expected: a file `extension\udemy-live-sync.crx` is created (sibling to the `udemy-live-sync` folder, per Chrome's `--pack-extension` convention).

- [ ] **Step 3: Move the .crx into the build folder and gitignore it**

```bash
mv extension/udemy-live-sync.crx extension/udemy-live-sync/build/udemy-live-sync.crx
```

Append to `.gitignore`:

```
extension/udemy-live-sync/build/*.crx
```

- [ ] **Step 4: Commit**

```bash
git add extension/udemy-live-sync/build/pack_extension.ps1 .gitignore
git commit -m "feat: add Chrome extension .crx packing script"
```

---

### Task 3: Write the local update-manifest XML

**Files:**
- Create: `extension/udemy-live-sync/build/generate_update_manifest.py`

- [ ] **Step 1: Write the generator script**

Create `extension/udemy-live-sync/build/generate_update_manifest.py`:

```python
"""Generate the Omaha-style update-manifest XML Chrome's updater reads to
find and install a self-hosted (non-Web-Store) extension, per
docs/superpowers/specs/2026-08-01-installer-packaging-design.md Task 0.
"""
import argparse
import json
import pathlib


TEMPLATE = """<?xml version='1.0' encoding='UTF-8'?>
<gupdate xmlns='http://www.google.com/update2/response' protocol='2.0'>
  <app appid='{extension_id}'>
    <updatecheck codebase='{crx_file_url}' version='{version}' />
  </app>
</gupdate>
"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--extension-id", required=True)
    parser.add_argument("--crx-path", required=True, help="Absolute filesystem path to the .crx")
    parser.add_argument("--manifest-json", required=True, help="Path to the extension's manifest.json (reads version)")
    parser.add_argument("--out", required=True, help="Path to write the update manifest XML")
    args = parser.parse_args()

    with open(args.manifest_json, "r", encoding="utf-8") as f:
        version = json.load(f)["version"]

    crx_url = pathlib.Path(args.crx_path).resolve().as_uri()
    xml = TEMPLATE.format(extension_id=args.extension_id, crx_file_url=crx_url, version=version)

    with open(args.out, "w", encoding="utf-8") as f:
        f.write(xml)

    print(f"Wrote {args.out}")
    print(f"  extension_id: {args.extension_id}")
    print(f"  codebase:     {crx_url}")
    print(f"  version:      {version}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Run it, using the extension ID from Task 1 Step 4**

Run (replace `<EXTENSION_ID>` with the value printed in Task 1 Step 4):

```bash
python extension/udemy-live-sync/build/generate_update_manifest.py \
  --extension-id <EXTENSION_ID> \
  --crx-path extension/udemy-live-sync/build/udemy-live-sync.crx \
  --manifest-json extension/udemy-live-sync/manifest.json \
  --out extension/udemy-live-sync/build/update_manifest.xml
```

Expected output: the three printed lines (`extension_id`, `codebase`, `version`) with a `codebase` value starting with `file:///`. Open `update_manifest.xml` and confirm it matches the `TEMPLATE` shape with real values substituted (no `{{...}}` placeholders left).

- [ ] **Step 3: Commit**

```bash
git add extension/udemy-live-sync/build/generate_update_manifest.py
git commit -m "feat: add Chrome extension update-manifest generator"
```

---

### Task 4: Write the registry policy value

**Files:**
- Create: `extension/udemy-live-sync/build/install_registry_policy.ps1`

- [ ] **Step 1: Write the registry script**

Create `extension/udemy-live-sync/build/install_registry_policy.ps1`:

```powershell
# Writes the Chrome ExtensionInstallForcelist policy so Chrome force-installs
# the extension pinned in Task 1. Must be run as Administrator.
param(
    [Parameter(Mandatory = $true)][string]$ExtensionId,
    [Parameter(Mandatory = $true)][string]$UpdateManifestPath
)

$RegRoot = "HKLM:\SOFTWARE\Policies\Google\Chrome"
$RegPath = "$RegRoot\ExtensionInstallForcelist"

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)) {
    Write-Error "This script must be run as Administrator."
    exit 1
}

$ManifestUri = ([System.Uri](Resolve-Path $UpdateManifestPath)).AbsoluteUri
$Value = "$ExtensionId;$ManifestUri"

New-Item -Path $RegPath -Force | Out-Null
Set-ItemProperty -Path $RegPath -Name "1" -Value $Value -Type String

Write-Output "Wrote registry value:"
Write-Output "  $RegPath\1 = $Value"
Write-Output ""
Write-Output "Fully quit Chrome (check Task Manager for leftover chrome.exe processes) and relaunch it for this to take effect."
```

- [ ] **Step 2: Run it as Administrator**

Open an **Administrator** PowerShell window, then run (replace `<EXTENSION_ID>` with Task 1's value):

```powershell
powershell -ExecutionPolicy Bypass -File extension\udemy-live-sync\build\install_registry_policy.ps1 `
  -ExtensionId <EXTENSION_ID> `
  -UpdateManifestPath extension\udemy-live-sync\build\update_manifest.xml
```

Expected output: the printed registry path and value, ending in the `file:///...update_manifest.xml` URI, plus the reminder to relaunch Chrome.

- [ ] **Step 3: Verify the registry value was written**

Run:

```powershell
Get-ItemProperty -Path "HKLM:\SOFTWARE\Policies\Google\Chrome\ExtensionInstallForcelist" -Name "1"
```

Expected: the same `<EXTENSION_ID>;file:///...` string echoed back.

- [ ] **Step 4: Commit**

```bash
git add extension/udemy-live-sync/build/install_registry_policy.ps1
git commit -m "feat: add Chrome ExtensionInstallForcelist registry script"
```

---

### Task 5: Manual verification in Chrome — THE GATE

This step cannot be automated (it's a live browser/GUI check). Do it carefully and record the actual result — this determines whether Phase 1/2 happen at all.

**Files:** none (verification only).

- [ ] **Step 1: Fully quit Chrome**

Close every Chrome window, then open Task Manager and confirm no `chrome.exe` processes remain (kill any leftovers — a background process keeps the old policy cached).

- [ ] **Step 2: Relaunch Chrome and check `chrome://policy`**

Navigate to `chrome://policy`, click "Reload policies", and search the page for `ExtensionInstallForcelist`.

Expected: an entry showing the `<EXTENSION_ID>;file:///...` value from Task 4, with status "OK" (not an error/warning badge).

- [ ] **Step 3: Check `chrome://extensions`**

Navigate to `chrome://extensions`.

Expected: the extension "Udemy, YouTube & Facebook Live Sync Companion" appears, its ID (shown when Developer Mode is toggled on) matches `<EXTENSION_ID>` from Task 1, and it shows a note that it was installed by enterprise policy (cannot be toggled off/removed from this UI).

- [ ] **Step 4: Confirm the content script actually runs**

Navigate to `https://www.youtube.com/` (one of the extension's `matches` patterns). Open DevTools console and confirm the extension's content script initializes (per its existing behavior — same check you'd use for the previously-working unpacked install).

- [ ] **Step 5: Record the outcome**

- **If Steps 2-4 all succeeded:** the gate passes. Proceed to Phase 1.
- **If any step failed** (policy shows an error, extension doesn't appear, or appears but content script doesn't run): **stop here.** Do not proceed to Phase 1/2. Capture the exact `chrome://policy` error text and the `chrome://extensions` state, and report back — per the spec, there is no fallback path to fall back to, so this needs a human decision (e.g. revisit the Non-Goals in the spec, or accept a scoped-down manual-load approach as a deliberate change, not a silent one).

- [ ] **Step 6: Commit the gate result as a note in the design spec**

If the gate passed, append a line to the end of `docs/superpowers/specs/2026-08-01-installer-packaging-design.md`:

```markdown

## Gate Result (Task 5)

Verified on [date] on [Chrome version, from chrome://version]: registry force-install of a self-hosted, non-Web-Store extension via a `file://` update manifest works as designed. Proceeding to Phase 1.
```

```bash
git add docs/superpowers/specs/2026-08-01-installer-packaging-design.md
git commit -m "docs: record Phase 0 gate result — registry force-install verified"
```

---

## Phase 1 — Backend PyInstaller Bundle

*(Only start this phase after Phase 0's Task 5 gate has passed.)*

### Task 6: Add a standalone server entry point

**Files:**
- Create: `packaging/run_server.py`
- Test: manual (Step 3 below)

- [ ] **Step 1: Write the entry point**

Create `packaging/run_server.py` (the FastAPI `app` instance lives at `app/main.py:105`, mounted with `/static` from `StaticFiles` at `app/main.py:3419`):

```python
"""Standalone entry point for the PyInstaller-bundled Video Dubber Studio
backend. Not used by the Docker/dev workflow (which runs
`uvicorn app.main:app` directly) — this exists only so PyInstaller has a
single importable script to build from.
"""
import webbrowser
import threading

import uvicorn

from app.main import app

HOST = "127.0.0.1"
PORT = 8899


def _open_browser_when_ready() -> None:
    import time
    import urllib.request

    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://{HOST}:{PORT}/", timeout=1)
            break
        except Exception:
            time.sleep(0.5)
    webbrowser.open(f"http://{HOST}:{PORT}/")


if __name__ == "__main__":
    threading.Thread(target=_open_browser_when_ready, daemon=True).start()
    uvicorn.run(app, host=HOST, port=PORT)
```

- [ ] **Step 2: Run it directly (not yet bundled) to confirm it works**

Run (repo root, existing dev environment):

```bash
python packaging/run_server.py
```

Expected: console prints uvicorn startup logs ("Uvicorn running on http://127.0.0.1:8899"), and the default browser opens to the app's UI within a few seconds. Stop with Ctrl+C.

- [ ] **Step 3: Commit**

```bash
git add packaging/run_server.py
git commit -m "feat: add standalone entry point for PyInstaller packaging"
```

---

### Task 7: Create the PyInstaller spec and build the bundle

**Files:**
- Create: `packaging/video_dubber_studio.spec`

- [ ] **Step 1: Install PyInstaller in the dev environment**

Run:

```bash
pip install pyinstaller
```

- [ ] **Step 2: Write the spec file**

Create `packaging/video_dubber_studio.spec` (onedir build; `datas` includes the static UI assets — hidden imports for `whisper`/`onnxruntime`/`torch` are listed as a starting point and will very likely need additions once you see the first `ModuleNotFoundError` at runtime, per the spec doc's explicit warning that this is iterative):

```python
# -*- mode: python ; coding: utf-8 -*-
import os

block_cipher = None
repo_root = os.path.abspath(os.path.join(os.path.dirname(SPECPATH), ".."))

a = Analysis(
    [os.path.join(repo_root, "packaging", "run_server.py")],
    pathex=[repo_root],
    binaries=[],
    datas=[
        (os.path.join(repo_root, "app", "static"), "app/static"),
    ],
    hiddenimports=[
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "whisper",
        "onnxruntime",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VideoDubberStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="VideoDubberStudio",
)
```

- [ ] **Step 3: Build it**

Run (repo root):

```bash
pyinstaller packaging/video_dubber_studio.spec --distpath packaging/dist --workpath packaging/build --noconfirm
```

Expected: exits 0, and `packaging/dist/VideoDubberStudio/VideoDubberStudio.exe` exists. **If it fails with `ModuleNotFoundError` at runtime in Step 4 (not at build time — PyInstaller's own build rarely fails outright, but the resulting exe can crash on missing hidden imports):** add the missing module name to `hiddenimports` in the spec and re-run this step. This loop is expected — budget several iterations, per the spec's explicit warning about `torch`/`whisper`/`onnxruntime` being hard PyInstaller targets.

- [ ] **Step 4: Smoke-test the bundled exe standalone**

Run:

```bash
packaging\dist\VideoDubberStudio\VideoDubberStudio.exe
```

Expected: same behavior as Task 6 Step 2 (uvicorn starts, browser opens to the UI) but running from the bundled folder with no dependency on the dev Python environment. Test on the current machine first; a true test of "no hidden dependency on this dev machine" happens in Phase 2's clean-VM test (Task 15).

- [ ] **Step 5: Add build output to `.gitignore` and commit the spec**

Append to `.gitignore`:

```
packaging/build/
packaging/dist/
```

```bash
git add packaging/video_dubber_studio.spec .gitignore
git commit -m "feat: add PyInstaller spec for the backend bundle"
```

---

### Task 8: Bundle `ffmpeg.exe` into the PyInstaller output

**Files:**
- Modify: `packaging/video_dubber_studio.spec`

- [ ] **Step 1: Add `ffmpeg.exe` to the spec's `datas`**

In `packaging/video_dubber_studio.spec`, change the `datas` list in the `Analysis(...)` call to:

```python
    datas=[
        (os.path.join(repo_root, "app", "static"), "app/static"),
        (os.path.join(repo_root, "ffmpeg.exe"), "."),
    ],
```

- [ ] **Step 2: Rebuild**

Run:

```bash
pyinstaller packaging/video_dubber_studio.spec --distpath packaging/dist --workpath packaging/build --noconfirm
```

Expected: `packaging/dist/VideoDubberStudio/ffmpeg.exe` now exists alongside `VideoDubberStudio.exe`.

- [ ] **Step 3: Verify the app finds it at runtime**

Run `packaging\dist\VideoDubberStudio\VideoDubberStudio.exe`, then check the console log for ffmpeg resolution (per `CLAUDE.md`: "`app/main.py` probes `ffmpeg.exe` → `ffmpeg` → PATH" — since the bundled `VideoDubberStudio.exe`'s working directory is the bundle folder containing `ffmpeg.exe`, the existing probe logic should find it without code changes). Confirm no "ffmpeg not found" warning appears in the startup log.

- [ ] **Step 4: Commit**

```bash
git add packaging/video_dubber_studio.spec
git commit -m "feat: bundle ffmpeg.exe into the PyInstaller output"
```

---

### Task 9: Bundle the Whisper model weights

**Files:**
- Create: `packaging/prefetch_models.py`
- Modify: `packaging/video_dubber_studio.spec`

- [ ] **Step 1: Write a prefetch script that downloads the model once at build time**

Create `packaging/prefetch_models.py`:

```python
"""Run once, before building the installer, to pre-download the Whisper
model into a local cache folder that gets bundled into the PyInstaller
output — so the shipped app never downloads a model at runtime, per the
installer design's "no first-run download" non-goal.
"""
import os

import whisper

MODEL_NAME = os.environ.get("WHISPER_MODEL", "small")
CACHE_DIR = os.path.join(os.path.dirname(__file__), "model_cache", "whisper")

if __name__ == "__main__":
    os.makedirs(CACHE_DIR, exist_ok=True)
    print(f"Downloading Whisper model '{MODEL_NAME}' into {CACHE_DIR} ...")
    whisper.load_model(MODEL_NAME, download_root=CACHE_DIR)
    print("Done.")
```

- [ ] **Step 2: Run it**

Run:

```bash
python packaging/prefetch_models.py
```

Expected: downloads complete, and `packaging/model_cache/whisper/` contains the model file(s) (e.g. `small.pt`).

- [ ] **Step 3: Point the bundled app at the prefetched cache and add it to `datas`**

In `packaging/run_server.py`, before the `uvicorn` import, set the cache directory so `whisper.load_model(...)` (called downstream in `app/dub_helpers.py`) finds the bundled weights instead of trying to download:

```python
import os

os.environ.setdefault(
    "WHISPER_MODEL_CACHE_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "model_cache", "whisper"),
)
```

This env var doesn't exist in the current codebase yet — cross-reference where `whisper.load_model` is actually called (`app/dub_helpers.py`, per `CLAUDE.md`'s pipeline description) and add a `download_root=os.environ.get("WHISPER_MODEL_CACHE_DIR")` argument there if it isn't already parameterized. Check with:

```bash
grep -n "whisper.load_model" app/dub_helpers.py
```

and adjust the call to pass `download_root` from the env var (default `None`, which preserves today's behavior for the dev/Docker front-ends).

Then add the cache folder to `packaging/video_dubber_studio.spec`'s `datas`:

```python
        (os.path.join(repo_root, "packaging", "model_cache", "whisper"), "model_cache/whisper"),
```

- [ ] **Step 4: Rebuild and verify offline**

Run:

```bash
pyinstaller packaging/video_dubber_studio.spec --distpath packaging/dist --workpath packaging/build --noconfirm
```

Then disconnect from the network (or block it) and run `packaging\dist\VideoDubberStudio\VideoDubberStudio.exe`, start a transcription job, and confirm it does **not** attempt a download (no network-error stall on first Whisper call).

- [ ] **Step 5: Commit**

```bash
git add packaging/prefetch_models.py packaging/run_server.py packaging/video_dubber_studio.spec app/dub_helpers.py
git commit -m "feat: bundle Whisper model weights, no first-run download"
```

---

### Task 10: Bundle the VieNeu-TTS ONNX models

**Files:**
- Modify: `packaging/video_dubber_studio.spec`

- [ ] **Step 1: Locate VieNeu-TTS's model cache directory**

Per `CLAUDE.md`, the Docker setup mounts a `vieneu-cache` volume for the HuggingFace model cache. Run:

```bash
python -c "import vieneu, os; print(os.path.dirname(vieneu.__file__))"
```

then check that package's source (or its README/config) for the exact default cache path it downloads to on first use — this is the directory to prefetch and bundle. Confirm by running a single local synth call in the existing dev environment and checking `%USERPROFILE%\.cache` (or wherever it lands) for newly-created files.

- [ ] **Step 2: Copy the populated cache into `packaging/model_cache/vieneu/` and add to `datas`**

Once the real cache directory is confirmed from Step 1, copy its contents into `packaging/model_cache/vieneu/`, and add to `packaging/video_dubber_studio.spec`'s `datas`:

```python
        (os.path.join(repo_root, "packaging", "model_cache", "vieneu"), "model_cache/vieneu"),
```

Then set the equivalent cache-directory env var for VieNeu in `packaging/run_server.py` (mirroring Task 9 Step 3's pattern) — the exact env var name depends on what Step 1 found VieNeu actually reads (e.g. `HF_HOME` or a package-specific override); confirm from VieNeu's own docs/source rather than guessing.

- [ ] **Step 3: Rebuild and verify offline**

Same verification shape as Task 9 Step 4, but exercising a VieNeu-TTS synth call instead of Whisper transcription.

- [ ] **Step 4: Commit**

```bash
git add packaging/video_dubber_studio.spec packaging/run_server.py
git commit -m "feat: bundle VieNeu-TTS ONNX models, no first-run download"
```

---

## Phase 2 — Inno Setup Installer

### Task 11: Base Inno Setup script

**Files:**
- Create: `packaging/installer.iss`

- [ ] **Step 1: Install Inno Setup**

Download and install Inno Setup 6 from the official site on the build machine (manual, one-time — this is build tooling, not something to script/automate).

- [ ] **Step 2: Write the base script**

Create `packaging/installer.iss`:

```ini
[Setup]
AppName=Video Dubber Studio
AppVersion=1.0.0
DefaultDirName={autopf}\VideoDubberStudio
DefaultGroupName=Video Dubber Studio
OutputBaseFilename=VideoDubberStudioSetup
OutputDir=packaging\installer_output
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64

[Files]
Source: "packaging\dist\VideoDubberStudio\*"; DestDir: "{app}"; Flags: recursesubdirs

[Icons]
Name: "{group}\Video Dubber Studio"; Filename: "{app}\VideoDubberStudio.exe"
Name: "{autodesktop}\Video Dubber Studio"; Filename: "{app}\VideoDubberStudio.exe"

[Run]
Filename: "{app}\VideoDubberStudio.exe"; Description: "Launch Video Dubber Studio now"; Flags: postinstall nowait skipifsilent
```

- [ ] **Step 3: Build the installer**

Run (Inno Setup's compiler, typically installed at this path):

```powershell
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" packaging\installer.iss
```

Expected: `packaging\installer_output\VideoDubberStudioSetup.exe` is created with exit code 0.

- [ ] **Step 4: Test the installer on the current machine**

Run the produced `VideoDubberStudioSetup.exe`, click through Next → Next → Finish, confirm a Desktop shortcut and Start Menu entry are created, and that launching the shortcut starts the backend and opens the browser (same behavior as Task 7 Step 4, now via the installed copy).

- [ ] **Step 5: Add installer output to `.gitignore` and commit**

Append to `.gitignore`:

```
packaging/installer_output/
```

```bash
git add packaging/installer.iss .gitignore
git commit -m "feat: add base Inno Setup installer script"
```

---

### Task 12: Silent eSpeak NG install step

**Files:**
- Modify: `packaging/installer.iss`

- [ ] **Step 1: Download the official eSpeak NG Windows MSI**

Download the `.msi` from the eSpeak NG GitHub releases page (per `CLAUDE.md`'s Dependencies section) and place it at `packaging/vendor/espeak-ng-x64.msi` (create the `vendor` folder). Add `packaging/vendor/*.msi` to `.gitignore` (binary vendor artifact, not source).

- [ ] **Step 2: Wire it into the installer as a silent child-install step**

Add to `packaging/installer.iss`:

```ini
[Files]
Source: "packaging\dist\VideoDubberStudio\*"; DestDir: "{app}"; Flags: recursesubdirs
Source: "packaging\vendor\espeak-ng-x64.msi"; DestDir: "{tmp}"; Flags: deleteafterinstall

[Run]
Filename: "msiexec.exe"; Parameters: "/i ""{tmp}\espeak-ng-x64.msi"" /quiet /norestart"; StatusMsg: "Installing eSpeak NG..."; Flags: waituntilterminated
Filename: "{app}\VideoDubberStudio.exe"; Description: "Launch Video Dubber Studio now"; Flags: postinstall nowait skipifsilent
```

(The `msiexec` line must come **before** the "Launch Video Dubber Studio now" line so eSpeak NG is present before first launch.)

- [ ] **Step 3: Rebuild and verify silent install**

Rebuild per Task 11 Step 3, then run the installer on a machine without eSpeak NG already present. After install completes, confirm eSpeak NG is registered (check `Add or Remove Programs` for "eSpeak NG", or check its typical install path under `C:\Program Files\eSpeak NG\`) — with no eSpeak NG UI/wizard ever appearing during the Video Dubber Studio install.

- [ ] **Step 4: Commit**

```bash
git add packaging/installer.iss .gitignore
git commit -m "feat: silently install eSpeak NG from the main installer"
```

---

### Task 13: Wire in the extension `.crx` + registry force-install

**Files:**
- Modify: `packaging/installer.iss`

- [ ] **Step 1: Add the packed extension artifacts as installer files**

Add to `packaging/installer.iss`'s `[Files]` section (using the artifacts produced in Phase 0, Tasks 2-3):

```ini
Source: "extension\udemy-live-sync\build\udemy-live-sync.crx"; DestDir: "{app}\extension"; Flags: ignoreversion
Source: "extension\udemy-live-sync\build\update_manifest.xml"; DestDir: "{app}\extension"; Flags: ignoreversion
```

- [ ] **Step 2: Regenerate the update manifest to reference the *installed* path, not the dev machine's path**

The `update_manifest.xml` built in Phase 0 Task 3 points at a `file://` path on the *dev* machine. Before packaging, re-run Task 3's generator with `--crx-path` pointing at the eventual **installed** location instead:

```bash
python extension/udemy-live-sync/build/generate_update_manifest.py \
  --extension-id <EXTENSION_ID> \
  --crx-path "C:\Program Files\VideoDubberStudio\extension\udemy-live-sync.crx" \
  --manifest-json extension/udemy-live-sync/manifest.json \
  --out extension/udemy-live-sync/build/update_manifest.xml
```

(`{autopf}` in Inno Setup resolves to `C:\Program Files` in 64-bit mode per `DefaultDirName={autopf}\VideoDubberStudio` in Task 11 — confirm this matches by checking the actual install path after a test install, and regenerate again if it differs, e.g. on a 32-bit target.)

- [ ] **Step 3: Add a post-install registry-write step using `[Registry]`**

Add to `packaging/installer.iss`:

```ini
[Registry]
Root: HKLM; Subkey: "SOFTWARE\Policies\Google\Chrome\ExtensionInstallForcelist"; ValueType: string; ValueName: "1"; ValueData: "<EXTENSION_ID>;file:///{app}\extension\update_manifest.xml"; Flags: uninsdeletevalue
```

Replace `<EXTENSION_ID>` with the literal ID from Phase 0 Task 1. Note `Flags: uninsdeletevalue` — this ensures uninstalling Video Dubber Studio also removes the registry policy (needed for Task 15's uninstall test).

- [ ] **Step 4: Add a "close and relaunch Chrome" prompt**

Add to `packaging/installer.iss`'s `[Run]` section, after the eSpeak/registry steps and before the final launch line:

```ini
Filename: "taskkill.exe"; Parameters: "/IM chrome.exe /F"; Flags: runhidden skipifdoesntexist; StatusMsg: "Closing Chrome so the extension can load..."
```

- [ ] **Step 5: Rebuild and re-run the Phase 0 verification (Task 5) against the installed copy**

Rebuild per Task 11 Step 3, run the installer, then repeat Task 5's Steps 2-4 (chrome://policy, chrome://extensions, content-script check) — this time against the installer-driven install rather than the manual Phase 0 scripts, to confirm the packaged path reproduces the same verified result.

- [ ] **Step 6: Commit**

```bash
git add packaging/installer.iss
git commit -m "feat: wire Chrome extension force-install into the installer"
```

---

### Task 14: Clean-machine installer test

**Files:** none (test only).

- [ ] **Step 1: Provision a clean Windows VM**

Use a fresh Windows 10/11 VM (or a machine you're confident has none of this project's dev tooling): no Python, no eSpeak NG, no Chrome policies already set, Chrome installed at its default location.

- [ ] **Step 2: Copy over only `VideoDubberStudioSetup.exe` and run it**

Confirm: UAC prompt appears, wizard completes, eSpeak NG installs silently (Task 12), the extension force-installs (Task 13), a Desktop/Start Menu shortcut exists, and clicking it starts the backend and opens the browser to a working UI with no missing-DLL or missing-model errors.

- [ ] **Step 3: Record and fix any environment-dependent failures**

Any failure here (missing DLL, missing hidden import, a path assumption that only holds on the dev machine) is a real bug uncovered by this test — fix it in the relevant Phase 1/2 task and rebuild, rather than patching around it directly in the VM.

---

### Task 15: Uninstall verification

**Files:** none (test only).

- [ ] **Step 1: Uninstall via "Add or Remove Programs"**

On the same VM from Task 14, uninstall "Video Dubber Studio".

- [ ] **Step 2: Verify full cleanup**

Confirm:
- The install directory (`C:\Program Files\VideoDubberStudio\`) no longer exists (or only contains files a user added themselves).
- `Get-ItemProperty -Path "HKLM:\SOFTWARE\Policies\Google\Chrome\ExtensionInstallForcelist" -Name "1"` (from Task 4 Step 3) now errors with "property does not exist" — confirming `Flags: uninsdeletevalue` (Task 13 Step 3) worked.
- After relaunching Chrome, `chrome://extensions` no longer shows the Video Dubber Studio companion extension.

- [ ] **Step 3: If any of Step 2's checks fail**, fix the corresponding Inno Setup directive (most likely a missing `uninsdeletevalue`/`uninsdeletekey` flag) in `packaging/installer.iss`, rebuild, and repeat Tasks 14-15 end to end.

---

## Self-Review Notes

- **Spec coverage:** Phase 0 = spec's "Step 0: Spike" section. Phase 1 = spec's "Backend bundle" section. Phase 2 = spec's "Installer" + "Chrome extension auto-install" sections. Task 15 = spec's "Testing / Rollout" item 3. Task 14 = spec's "Testing / Rollout" item 2. Phase 0 Task 5 = spec's "Testing / Rollout" item 1.
- **Gate enforcement:** Phase 1's header explicitly states it only starts after Phase 0 Task 5 passes, matching the spec's "hard gate" framing and the Non-Goals section's "no fallback" decision (a failed gate is reported back, not silently downgraded).
- **Known unknowns flagged, not hidden:** Task 7 (PyInstaller hidden imports) and Task 10 (VieNeu's actual cache path/env var) both explicitly call out that a value must be discovered by running real commands during implementation rather than assumed up front — consistent with not overstating certainty about untested library internals.
