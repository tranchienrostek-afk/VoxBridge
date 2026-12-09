# Dashboard and extension UI — "Giấy & mực" (redesigned 2026-11-29)

Status: installed in the working tree, uncommitted. On 2026-11-29 it passed the read-only
browser checks against the running server (68 of 68, after the owner started it at 21:57).
The extension was only rendered in a harness; it was not loaded in the owner's Chrome.

## Design language

- Light theme = ink on warm paper, dark theme = chalk on a blackboard. Primary = blue ink,
  accent = highlighter yellow (used for "running now" and the active nav item).
- All colours are tokens in `app/static/css/tokens.css` (opaque hex only, so contrast can be
  checked). Fonts are self-hosted: Be Vietnam Pro + JetBrains Mono in `app/static/fonts/`.
- The extension cannot load the dashboard's stylesheet. `popup.css` holds a copy of the tokens
  (light + dark by `prefers-color-scheme`); `panel.css` holds the dark half as `--ls-*`
  variables scoped to the extension's own elements. Change the three places together.

## Dashboard layout (`app/static/`)

- `index.html`: sidebar shell (top bar + bottom nav at ≤ 960 px), five views with the same ids
  as before: workspace, courses, history, learning, settings.
- `css/`: `fonts, tokens, base, shell, controls, fields, groups, workspace, progress, result,
  batches, batch-list, data` — linked in this order; each file ≤ 800 lines.
- New scripts: `job-form-ui.js` (three-way "Cách dịch" choice that drives the hidden
  `aiAutoCheck` / `autoTranslateCheck`, source chip) and `batch-view-ui.js` (sub-tabs of the
  courses view, batch filter with counts). Both are UMD with pure parts tested by `node --test`.
- Data tables turn into one card per row when the table area (not the window) is narrower than
  860 px: container query on `.table-scroll` in `css/data.css`.

## Invariants (the redesign kept them; keep them)

- `app.js` builds the job `FormData` by hand from element ids. Ids and form fields must not
  change: `python -m validation.ui.dom_contract --baseline <old> --candidate app/static`.
- Scripts show and hide parts with the `.hidden` class (dashboard) and the `hidden` attribute
  (extension). A rule that sets `display` on such a part must not win over them.
- Extension UI floats over the host page (`position: fixed`) and never resizes its video.
- Existing dashboard scripts were changed only through `scratch/ui-redesign/js_edits.py`, and
  `content.js` only through `scratch/ui-redesign/ext_edits.py` (exact-count text edits).

## How to check a UI change

```bash
python -m validation.ui.smoke --static app/static --baseline scratch/ui-redesign/rollback/static
python -m validation.ui.smoke --live http://127.0.0.1:8899       # running server, read-only
python -m validation.ui.capture --static app/static --label <name> --viewports desktop,tablet,mobile --themes light,dark
python -m validation.ui.extension_shots --label <name>           # popup + in-page panel, no install
python -m validation.ui.contrast && python -m validation.ui.extension_contrast
python -m pytest tests/test_static_ui.py tests/test_static_assets_served.py tests/test_ui_dom_contract.py -q
node --test tests/static_js/*.test.js tests/extension/*.test.js   # pass file names, not folders
```

`smoke` and `capture` serve `/api/*` from fixtures in `temp_runs/ui/fixtures/` (recorded with
`python -m validation.ui.fixtures`). Those fixtures hold the owner's private job URLs: the
folder is gitignored and must stay out of git.

## Old UI and rollback

- The old dashboard is served at `/static/classic/index.html` (link in the new footer).
- `python scratch/ui-redesign/cutover.py rollback` restores the old dashboard (byte for byte,
  checked against `scratch/ui-redesign/baseline.sha256`), its tests, and the old extension
  files. `rollback dashboard` or `rollback extension` restores one of the two.
- `cutover.py apply` re-syncs `app/static` from `scratch/ui-redesign/stage/`. Both commands
  refuse to run when a file they would overwrite was edited after the last `apply` (the edit
  would be lost); `--force` overrides. Tested by `scratch/ui-redesign/test_cutover.py`.
- So, until the redesign is accepted: fix the stage (or `js_edits.py` / `ext_edits.py`) and
  run `apply`, or edit `app/static` directly and stop using `apply`.
- Once the owner accepts the new UI: delete `app/static/classic/` and `scratch/ui-redesign/`;
  the test `test_previous_ui_loads_only_its_own_copies` then skips by itself.

## Not done

- The Coursera coach note (`coach-translate.js`) keeps its inline style: it is text inside
  Coursera's own page, not a panel of ours.
- Some run-time status lines of the dashboard still start with an emoji mark.
- No visual check in Firefox or Safari; only Chromium was used.
- The extension was not tried in a real Chrome; `extension_shots` renders its real scripts on
  stand-in pages, which cannot show how the panels sit on the real sites.

Evidence and decisions: `.audit/ui-redesign.tsv`.
