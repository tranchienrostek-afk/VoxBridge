# Audiobook implementation review

- Implemented Markdown and plain text intake, resumable cue synthesis, exact built-in preset enforcement, FFmpeg exports, and dashboard playback.
- Local review identified cached or default voice substitution; resolved by passing immutable exact preset codes to the TTS worker and checking the saved preset fingerprint on resume.
- Focused Python suite passed 117, static JavaScript suite passed 83. Broad Python run passed 1,342 with one existing live YouTube preview test failing on outbound WinError 10013. The final strict preset path also passed its targeted tests.
- Chrome checked local upload, playback metadata, MP4 download, and state restoration. A real VieNeu run of a sample excerpt completed all three exports. The full sample attempt timed out after 12 of 31 cues.
- Feature code remains in the shared working tree. This archive commit contains only task records.
