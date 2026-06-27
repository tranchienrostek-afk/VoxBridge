# Requirements

User request: investigate why Vietnamese subtitles are delayed relative to the Vietnamese narration. Do not modify source code; read, evaluate, identify root cause, and propose a solution for perfect subtitle/audio alignment.

Scope:
- Inspect subtitle parsing, segment normalization, translation, TTS synthesis, audio overlay, and SRT/ASS artifact generation.
- Use existing artifacts to validate the hypothesis.
- No app source changes.

Success criteria:
- Identify the concrete data-flow mismatch causing subtitle delay.
- Quantify the issue from at least one real artifact.
- Provide an implementation-ready solution design without changing code in this task.
