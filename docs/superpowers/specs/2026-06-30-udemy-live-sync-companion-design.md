# Udemy Live Sync Companion Design

## Goal

Let a learner watch a Udemy lecture in their normal logged-in browser while this app plays a Vietnamese narration track in sync with the Udemy player. The feature must avoid downloading, recording, copying, or re-encoding the Udemy video. It only creates and serves the learner's Vietnamese audio/subtitle artifacts from transcript/subtitle data that the existing pipeline can already access.

## Non-Goals

- Do not bypass DRM, access controls, protected streams, or Udemy download restrictions.
- Do not record the screen, capture pixels, capture decrypted frames, or save any Udemy video.
- Do not iframe the Udemy player inside this FastAPI UI for the first milestone.
- Do not rewrite the current dubbing pipeline or replace existing video-output jobs.
- Do not publish the extension to the Chrome Web Store in this milestone; keep it as an unpacked local companion.

## Current Context

The app already accepts Udemy and YouTube URLs, exports Udemy cookies through a local browser helper, downloads English subtitles when available, translates segments, synthesizes TTS, and produces dubbed MP4/subtitle outputs. The strongest reusable pieces are:

- `app.downloader.download_subtitles_only(...)` for subtitle-only acquisition.
- `app.dub_helpers.parse_subtitle_file(...)` for Whisper-like timed segments.
- `acquire_guarded_translations(...)` for AI/Google/manual translation quality control.
- `app.dubbing.synthesize_tts_parallel(...)` for per-segment TTS aligned to source timings.
- `Job` progress/SSE infrastructure in `app/main.py`.

Chrome Manifest V3 supports content scripts declared by URL match patterns and host permissions. This makes an unpacked local extension a better fit than an iframe: Udemy remains in its own first-party browser tab, while the extension overlays a small controller and talks to the local FastAPI server.

## Proposed Design

Add a new job mode: `live_sync`. It produces a Vietnamese audio track and manifest for extension playback instead of requiring a downloaded source video. The extension runs on `https://*.udemy.com/*`, finds the lecture's active `video` element, and keeps a local `Audio` element synchronized to the Udemy player's time.

The feature has three units:

1. **Backend live-sync job**
   - Accept a Udemy URL and cookie reference/upload just like normal jobs.
   - Download subtitles only.
   - Parse, split, and merge segments using the existing subtitle helpers.
   - Translate using the existing auto/manual/AI paths.
   - Synthesize Vietnamese TTS per segment.
   - Merge those clips onto a full-duration audio timeline with silence between cues.
   - Save `output/<job_id>_live_sync.mp3` or `.wav` and `output/<job_id>_live_sync.json`.

2. **Local sync API**
   - Serve the audio file through a safe endpoint such as `/api/live-sync/{job_id}/audio`.
   - Serve a JSON manifest through `/api/live-sync/{job_id}/manifest`.
   - The manifest includes `job_id`, sanitized `source_url`, `lecture_id`, `duration`, `audio_url`, `segments`, and default sync settings.
   - Add CORS only for extension/local development origins needed by the unpacked extension. Do not expose cookies or secrets.

3. **Chrome/Edge extension companion**
   - Manifest V3 unpacked extension under `extension/udemy-live-sync/`.
   - Content script matches `https://*.udemy.com/*`.
   - Injects a compact panel with job ID input, connect button, mute-original toggle, offset controls, and sync status.
   - Uses `fetch("http://127.0.0.1:<port>/api/live-sync/<job_id>/manifest")`.
   - Creates an `Audio` object pointing at the local audio URL.
   - Listens to Udemy `video` events: `play`, `pause`, `seeking`, `seeked`, `ratechange`, `timeupdate`, and `ended`.
   - Keeps audio and video within a drift threshold by resyncing `audio.currentTime`.

## Sync Algorithm

The content script should choose the longest visible `video` element on the page as the primary player. If no usable player exists, it shows `Waiting for Udemy video`.

On connect:

1. Load the manifest.
2. Create the local audio element with `preload = "auto"`.
3. Attach listeners to the Udemy video element.
4. Copy the Udemy video's paused/play state to the audio.
5. Set `audio.currentTime = max(0, video.currentTime + offsetSeconds)`.

During playback:

- If the Udemy video pauses, pause the Vietnamese audio.
- If the Udemy video plays, seek the Vietnamese audio to the current Udemy time plus offset, then play it.
- If the learner seeks, immediately resync to the new video time.
- If playback rate changes, set `audio.playbackRate = video.playbackRate`.
- Every 500-1000 ms, compare drift. If `abs(audio.currentTime - (video.currentTime + offsetSeconds)) > 0.30`, seek the audio back into alignment.
- When the Udemy video ends, pause audio and reset status to idle.

Manual offset controls should adjust `offsetSeconds` in 100 ms steps and persist per `job_id` in `chrome.storage.local`.

## User Flow

1. In the app, the user selects `Live sync with Udemy tab`.
2. The user creates or uploads Udemy cookies as they do today.
3. The job downloads only subtitles and prepares Vietnamese audio.
4. The result screen shows:
   - `Open Udemy lecture`
   - `Copy live sync job ID`
   - `Install/open extension companion` guidance
5. The user opens the Udemy lecture in Chrome/Edge.
6. The extension panel detects the video and asks for the job ID.
7. The user clicks `Connect`.
8. The user presses play on Udemy; Vietnamese narration follows the player.

## Persistence And Reuse

Live-sync artifacts should be persistent by default. A completed live-sync run should not be treated as a throwaway job.

Store generated audio and manifests under a stable live-sync artifact directory such as `output/live_sync/<sync_id>/`. The `sync_id` should be derived from the Udemy lecture ID plus the settings that affect audio output: source URL host, subtitle checksum, target language, TTS engine, selected voice, content mode, AI/manual translation mode, and translation text hash when manual translation is used.

Maintain a small index file, such as `output/live_sync/index.json`, mapping `(lecture_id, config_hash)` to the latest manifest path. When the user creates a new live-sync job for the same lecture with the same settings, the backend should reuse the existing audio and manifest instead of downloading subtitles, translating, and synthesizing TTS again. The UI should show this as a cache hit.

The extension should also remember the last connected `sync_id` per Udemy lecture URL in `chrome.storage.local`. When the user returns to the same lecture days later, the panel can suggest the previous narration track. The local FastAPI app still needs to be running; if it is not, the extension should show `Local app offline`. The extension should not autoplay narration on page load without user action, because browser autoplay policies may block audio; clicking `Connect` unlocks the local audio for that session.

Users should have a clear `Rebuild Vietnamese audio` action when they change voice, translation style, or want to regenerate the narration.

## Error Handling

- If subtitles are unavailable, the live-sync job fails with a clear message: this mode needs timed text because it does not download video/audio for Whisper.
- If translation is manual, the job can pause at `awaiting_translation` using the existing translation panel.
- If TTS synthesis fails for a cue, preserve silence for that cue and record a quality event, matching the app's fail-open behavior where possible.
- If the local server is unreachable, the extension shows `Local app offline`.
- If the job ID is unknown, the extension shows `Live sync job not found`.
- If no Udemy video is found, the extension keeps polling for a player without reloading the page.
- If the user navigates to another lecture, the extension disconnects unless the same job is explicitly reconnected.

## Security And Privacy

- The extension must never read or send Udemy cookies.
- The extension must not inspect network stream URLs or media license responses.
- The backend must not expose cookie values through manifests, logs, or extension APIs.
- The live-sync API should only serve files under `OUTPUT_DIR` by resolving paths and rejecting traversal.
- The manifest's source URL must be sanitized before returning to the extension.
- The extension should request narrow host permissions: `https://*.udemy.com/*` and `http://127.0.0.1/*`.

## Testing Strategy

Backend tests:

- Creating a `live_sync` job accepts Udemy URLs with a valid cookie reference.
- `live_sync` rejects YouTube or unsupported sources in the first milestone if the UI labels it Udemy-specific.
- Subtitle-only success produces a manifest and audio artifact without calling `download_lecture`.
- Missing subtitles returns a clear error.
- Manifest and audio endpoints reject path traversal and unknown job IDs.

Extension tests:

- Unit-test the pure sync controller with fake video/audio objects.
- Verify play, pause, seek, rate change, drift correction, offset persistence, and reconnect behavior.
- Manual browser verification on a local test page with a normal `<video>` element before using Udemy.

Manual acceptance:

- Prepare a live-sync job from a Udemy lecture with available subtitles.
- Open the lecture normally in Chrome/Edge.
- Connect the extension to the job.
- Pause, seek, and change playback rate; Vietnamese audio remains synchronized within about 300 ms after correction.
- No Udemy video file is created in `downloads/`, `output/`, or `temp_runs/`.

## Implementation Notes

- Prefer `.mp3` for extension playback if generated reliably; use `.wav` for the first working pass if that matches current TTS artifacts better.
- Build the full-duration audio timeline from segment start times so silence preserves alignment.
- Keep the first milestone one-lecture-at-a-time. Course playlists and auto-advance are out of scope for this milestone.
- Add UI copy that explains this mode watches Udemy in the user's browser and overlays local Vietnamese narration.
- Keep the normal MP4 dubbing job unchanged. `live_sync` is an additional acquisition/output mode.

## Acceptance Criteria

- A user can create a live-sync job from a Udemy lecture that has downloadable subtitles.
- The app produces a Vietnamese narration audio file and a manifest for the extension.
- Returning to the same lecture with the same settings reuses the persisted live-sync artifact instead of regenerating translation and TTS.
- The extension can connect to the local app, find the Udemy player, and sync audio to play/pause/seek/rate changes.
- The feature does not save, record, download, or transform the Udemy video.
- Existing normal dubbing jobs and subtitle rendering continue to work.
