# Requirements

User reports the Video Dubber used to be fast with multiple VieNeu workers, but voices were inconsistent even when a single voice was selected. A later change forced a single worker, which made the selected voice stable but made TTS very slow.

Goal:
- Identify the exact root cause of the voice mixing.
- Identify why the current run is slow.
- Provide a concrete remediation plan that restores speed without reintroducing voice mixing.

Scope:
- Diagnosis only; no application code edits in this task.
- Preserve existing user changes in the worktree.
