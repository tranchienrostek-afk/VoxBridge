# Installer Packaging Design — "Video Dubber Studio Setup"

## Goal

Package the existing two-part product — the `app/` FastAPI dubbing service (Whisper transcription, VieNeu-TTS synthesis, ffmpeg mux) and the `extension/udemy-live-sync/` Chrome MV3 companion — into a single Windows installer (`VideoDubberStudioSetup.exe`) that a non-technical friend can run end to end: Next → Next → Finish, with zero manual Chrome configuration (no "enable Developer mode", no "Load unpacked"). Intended for broad distribution to many different people's machines, not just one one-off install.

## Non-Goals

- Not building a Docker-based distribution — the target machine has no Docker Desktop and shouldn't need it.
- Not making the backend an always-on Windows service / auto-start-on-login process. It runs only when the user launches it via a shortcut.
- Not downloading AI models on first run — all model weights ship inside the installer so the app works offline immediately after install.
- Not providing a manual "Load unpacked" fallback UI for the Chrome extension. The extension install path is committed 100% to the registry force-install mechanism; if that mechanism fails on a given machine, there is no in-product recovery flow (see Risks).
- Not publishing to the Chrome Web Store in this milestone.
- Not solving macOS/Linux distribution — Windows only, matching the existing root-level CLI scripts' Windows-first bundling convention (`ffmpeg.exe` committed to the repo, `.bat` launchers).

## Current Context

- `app/` is a FastAPI service (`uvicorn app.main:app`) with heavy ML dependencies: `whisper` (small model, transcription), VieNeu-TTS (ONNX runtime models, requires eSpeak NG for phonemization), `deep_translator`, `pydub`, and a bundled `ffmpeg.exe` at the repo root that both front-ends already probe for (`ffmpeg.exe` → `ffmpeg` → PATH).
- `extension/udemy-live-sync/` is an unpacked Manifest V3 extension (`manifest.json`, `background.js`, `content.js`, `sync-controller.js`, `panel.css`) that talks to the local FastAPI server over `http://127.0.0.1:<port>` and overlays a sync controller on Udemy/YouTube/Facebook/X/Instagram/LinkedIn tabs. Today it is loaded manually via `chrome://extensions` → Developer mode → Load unpacked, which just broke for this user when the project moved from `D:\` to `C:\` (unpacked extensions are registered by absolute path).
- There is no existing packaging/build tooling in the repo (no PyInstaller spec, no Inno Setup script, no CI build step producing an installer). This is new tooling, not a refactor of existing code.
- eSpeak NG is documented in `CLAUDE.md` as a required native Windows dependency, installed today via a manually-downloaded `.msi`.

## Proposed Design

Three units, built in this order so the highest-risk piece is validated first:

### 0. Spike: validate registry force-install before building anything else

Before investing in PyInstaller/Inno Setup work, manually prove the core mechanism on a real Windows box with a real Chrome install:

1. Add a `"key"` field to `extension/udemy-live-sync/manifest.json` (base64 of a generated RSA public key) so the extension gets a stable, deterministic ID instead of a random per-load-path ID.
2. Pack the extension into a signed `.crx` using `chrome.exe --pack-extension=<dir> --pack-extension-key=<pem>`.
3. Write a local Omaha-style update-manifest XML pointing at the `.crx` via a `file://` path.
4. Set `HKLM\SOFTWARE\Policies\Google\Chrome\ExtensionInstallForcelist\1` = `"<extension_id>;file:///C:/path/to/update_manifest.xml"`.
5. Fully close and relaunch Chrome, then confirm the extension appears in `chrome://extensions` as "installed by enterprise policy" and actually runs its content script.

**This step is a hard gate for the rest of the plan.** [Unverified] Whether Chrome's updater accepts a `file://` codebase URL for a force-installed, non-Web-Store extension on an unmanaged consumer Windows machine on the current Chrome release is something I cannot confirm without this hands-on test — Google has progressively tightened non-Web-Store force-install policies over the years specifically to fight adware abuse of this exact mechanism. If the spike fails, this design's core premise (100% automatic, zero manual steps) is not achievable as scoped, and that must be reported back rather than silently downgraded to a manual flow (which the Non-Goals section explicitly excludes).

### 1. Backend bundle — PyInstaller (onedir)

- Build `app/` into a self-contained onedir bundle (not onefile — onefile's runtime self-extraction is slower and historically less reliable with `torch`/`onnxruntime`'s binary extension modules).
- Bundle inputs: the repo's `ffmpeg.exe`, the Whisper `small` model weights, and the VieNeu-TTS ONNX model files — all fetched/verified once at build time and shipped inside the installer payload, per the "no first-run download" non-goal.
- Expect real friction here: `torch`, `whisper`, and `onnxruntime` are known-hard PyInstaller targets (hidden imports, missing DLLs, large hidden data files). Budget explicit iteration time in the plan for this rather than treating it as a one-shot step.

### 2. Installer — Inno Setup

- Standard Next → Next → Finish wizard, requesting admin elevation (required for both the registry write and the eSpeak NG MSI install).
- Install steps, in order: copy the PyInstaller backend bundle → silently run the bundled eSpeak NG installer (`msiexec /i espeak-ng-*.msi /quiet /norestart`) → copy the packed extension (`.crx` + update-manifest XML) into the install directory → write the `ExtensionInstallForcelist` registry value from the spike → create a Desktop/Start Menu shortcut that launches the backend and opens the default browser to `http://127.0.0.1:8899` → detect whether Chrome is currently running and, if so, prompt to close/relaunch it so the new policy takes effect immediately.
- Uninstaller must remove the registry value, the shortcut, and the install directory as a matched pair to the install steps.

### 3. Chrome extension auto-install (committed to registry, no fallback)

Implementation is exactly what the spike in step 0 validates, wired into the Inno Setup install steps in step 2. No separate manual-load code path is built.

## Data Flow — Install Time

1. User double-clicks `VideoDubberStudioSetup.exe` → UAC prompt → wizard.
2. Files land under `C:\Program Files\VideoDubberStudio\` (backend bundle, models, extension `.crx` + manifest).
3. eSpeak NG MSI runs silently.
4. Registry `ExtensionInstallForcelist` value is written.
5. Shortcut created.
6. If Chrome is running, installer offers to close and relaunch it so the policy applies without a reboot.
7. Done — no post-install manual steps.

## Data Flow — Run Time

1. User clicks the shortcut → backend process starts (foreground or minimized console) → default browser opens to `http://127.0.0.1:8899`.
2. User navigates to Udemy/YouTube/etc. in Chrome as normal → the already-force-installed extension's content script activates per its existing `matches` patterns and talks to the local backend, same as today's manual-load behavior.

## Error Handling

Because there is intentionally no in-product fallback for a failed extension install, operational visibility has to compensate:

- The installer writes a step-by-step log (each install step + pass/fail) to a fixed path (e.g. `%LOCALAPPDATA%\VideoDubberStudio\install.log`) so a failure on a friend's machine is diagnosable from that file alone.
- Before writing the registry value, the installer checks whether Chrome is actually installed on the machine (registry/known install path) and fails loudly with a clear message if not, rather than silently writing a policy Chrome will never read.
- If UAC elevation is declined, the installer stops immediately with an explicit message that admin rights are required for the Chrome policy write and the eSpeak NG install — it does not silently continue with a partial install.

## Testing / Rollout Plan

1. **Spike first** (step 0 above) on a clean-ish real machine with Chrome already installed — this gates whether the rest of the plan is even viable as scoped.
2. Full installer test on a genuinely clean Windows VM/machine: no Python, no eSpeak NG, no dev tooling — to catch hidden dependencies on the current dev machine's environment.
3. Uninstall test: confirm the registry key, shortcut, and install directory are all fully removed and Chrome no longer force-loads the extension afterward.
4. Only after 1–3 pass, hand the installer to the actual friend(s) as the real-world test of the "zero manual steps" goal.
