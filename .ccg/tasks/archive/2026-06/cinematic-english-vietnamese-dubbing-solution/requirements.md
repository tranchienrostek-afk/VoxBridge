# Requirements

User asks for a deep solution for the most natural English-to-Vietnamese video dubbing workflow for TV drama / cinematic series.

The deliverable for this phase is not implementation yet. It must:
- Propose the ideal cinematic dubbing architecture.
- Compare that architecture with the current repository solution.
- Propose precise improvements mapped to the existing modules.
- Treat film/TV quality as the target, not lecture/video-course quality.
- Preserve Vietnamese naturalness, character intent, timing, performance, and final mix quality.

Current project context:
- Existing system is a Python/FastAPI dubbing pipeline for Udemy/YouTube style videos.
- Current strengths include subtitle bypass, Whisper/faster-whisper fallback, segment building, AI translation with duration budgets, VieNeu/edge_tts TTS, fit-refine loop, prosody matching, anti-drift overlay, and sidechain ducking.
- Current main gap is that it processes anonymous segments, while cinematic dubbing needs scene, character, performance, lip-sync, mix, and QC artifacts.
