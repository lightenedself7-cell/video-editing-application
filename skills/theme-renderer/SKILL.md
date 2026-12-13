---
name: theme-renderer
description: Render an approved editorial-directive.json with a theme's ready-made components, with no per-video graphics code. Use after the directive is validated, for themes that have a registry (clean-creator, teal-spotlight, personal, navy-amber, lime-tech, marker-board).
---

# Theme renderer

The agent writes the plan; this renders it. Each theme is a template: tokens (colours, fonts, motion timing),
a `registry.json` listing its components and their props, and a `components.py` that draws them.

## Using it

1. Pick components from `themes/<theme>/registry.json` and write them into the directive. A beat names a
   `component` and its `props`:
   ```json
   {"id": "b02", "treatment": "OVERLAY_CARD", "start": 7.4, "end": 23.6, "layout": {"x": 976, "y": 330, "width": 280, "height": 20},
    "component": "glass-card",
    "props": {"rows": [{"text": "Instant on **mobile**", "cue": 7.72}, {"text": "**$0** hosting", "cue": 12.22}]}}
   ```
   `cue` is the source time in seconds when that item appears (on its spoken word). `**bold**` marks the one
   emphasised word per line. Beats with no `component` stay clean presenter.
2. Validate: `.venv/bin/python skills/presenter-long-form-editor/scripts/validate_directive.py <directive>`.
   It rejects unknown components, wrong treatments, unknown or missing props, and cues outside their beat.
3. Render: `.venv/bin/python skills/theme-renderer/render_directive.py <project-dir>` (parallel chunks, audio copied
   from the source, progress lines appended to `ui-progress.jsonl`, safety numbers in `render/safe.json`).
   Check single frames first with `--png <frame> ...` (written to `<project-dir>/render/frames/`).
   Per the creator's ruling, do not make low-resolution previews; the render is full quality.

Agent rule: for a theme with a registry, write components, not graphics code. If a beat has no matching component,
mark it `custom_graphics` (see the long-form skill's "One-off graphics") and hand-build only that beat.

## Render and verify

`render_directive.py` renders in parallel chunks, then runs `verify_master.py`, which writes `reports/checks.json`
(full decode, size, frame rate, duration, loudness against the source, protected region untouched) and logs the
`verify` and `deliver` phases. The app calls it directly when the agent writes `{"status":"render-by-app"}`
(see `app/src/server/renderHandoff.ts` for when that is allowed), so a component-only job needs no agent for rendering,
checking or delivery.

## Clean Creator components (registry v1)

| Component | Treatment | Use for |
|---|---|---|
| `glass-card` | OVERLAY_CARD | up to 5 keyword rows beside the presenter, optional logo header |
| `kinetic-keyword` | SELECTIVE_TEXT | one key word with a small lead-in line |
| `question-beat` | SELECTIVE_TEXT | darkened footage and one caption line with a bold keyword |
| `side-column-list` | PRESENTER_INSET | presenter in a left column, title and check-mark rows |
| `recap-window` | PRESENTER_INSET | presenter window, caption, and check-mark recap cards |

Not yet components (still hand-built per video): screen-share framing with the presenter bubble, punch-ins,
full-screen roadmap and phone panels, chips over screens, compare cards. Add them to the registry as they recur.

## Flat light themes: personal, navy-amber, lime-tech

One shared pack (`renderer/flat.py`), restyled by each theme's `tokens.json` (canvas, accent, ink, ornament, highlight):

| Component | Treatment | Use for |
|---|---|---|
| `title-scene` | FULLSCREEN_MOTION | title on the canvas with corner ornaments, optional subtitle and key phrase |
| `checklist-scene` | FULLSCREEN_MOTION | numbered white cards, one per cue (up to 6) |
| `card-overlay` | OVERLAY_CARD | white card beside the presenter |
| `keyword-pill` | SELECTIVE_TEXT | one key word on an accent pill |
| `inset-checklist` | PRESENTER_INSET | presenter window on the left, numbered cards on the canvas |

A new flat theme is `tokens.json` + `registry.json` + a two-line `components.py`; see an existing one.
`warm-paper`, `dark-sketch`, `blackboard-style` and `colorful-purple` are hand-drawn or live-pen styles that need their own
handwriting fonts and sketch rendering, so they are not templated and stay hand-built.

## Teal Spotlight components (registry v1)

| Component | Treatment | Use for |
|---|---|---|
| `section-title` | FULLSCREEN_MOTION | dark title card, key phrase on a tilted marigold block, optional brand tiles |
| `spotlight-box` | FULLSCREEN_MOTION | zoom to a box (source pixels), dim and blur the rest, optional marker, up to 3 boxes (pans) |
| `lower-third-tag` | OVERLAY_CARD, SELECTIVE_TEXT | slanted tilted tag with bold shadow; layout box about 90 px tall |
| `explainer-card` | OVERLAY_CARD | light card with cue-timed rows and skeleton bars |
| `screen-share` | FULLSCREEN_MOTION | screen recording (`screen` rect, source pixels) in a rounded window on a dot grid, presenter (`presenter` rect) as a small marigold-ringed card at the left edge; `presenter_visibility` cues hide or bring it back, and the window grows to fill the space |

Not yet components: split-screen labels, glitch transition, glow sweep, word captions.
Titles use a second, condensed font face: tokens `fonts.display` / `display_width`, drawn with `face="display"`.

## Adding a component or a theme

- A component is: an entry in `registry.json` (treatments, `needs`, `props` schema, `touches_presenter`) and a function
  of the same name in `components.py` with the signature `fn(ctx, beat, props, t, out, S)`. A test fails if the two disagree.
- Sizes are written for 1280x720 and multiplied by `kit.u` (width / 1280). Layout comes from the beat (`layout`,
  `presenter_layout`), never from constants tied to one video.
- A new theme is a folder `themes/<id>/` with `tokens.json`, `registry.json`, `components.py` and its `fonts/`.
- Tests: `.venv/bin/python -m unittest discover -s skills/theme-renderer/tests -v` (about 30 s).

## Limits (step 1)

- Delivery size must equal source size.
- A card's soft glow may reach a few pixel levels into the protected region; `render/safe.json` reports the maximum.

## Marker Board components (registry v1)

Talking head plus whiteboard writing (black marker, one red accent). Handwriting writes on from each `cue`;
`**word**` gets a red underline. Style guide: `presenter-long-form-editor/references/themes/marker-board.md`.

| Component | Treatment | Use for |
|---|---|---|
| `board-title` | FULLSCREEN_MOTION | cut to the board: handwritten title, optional red key phrase with an underline |
| `board-list` | FULLSCREEN_MOTION | board title with a red underline, up to 5 points with hand-circled numbers (`numbered: false` for dashes) |
| `marker-words` | OVERLAY_CARD, SELECTIVE_TEXT | 1 to 4 handwritten lines beside the presenter, on a white panel (`panel: false` for a plain light wall) |
| `circle-word` | SELECTIVE_TEXT | one big word, then a red loop around it; optional lead-in line |
| `arrow-note` | OVERLAY_CARD, SELECTIVE_TEXT | short note plus a red arrow toward `direction` (left, right, up, down) inside its box |
| `board-inset` | PRESENTER_INSET | presenter in a hand-framed window, title and numbered points written on the board beside it |

Overlay components draw only inside their `layout` box. Font: Caveat (OFL), in the theme's `fonts/`.
Not yet components: sound effects, a visible pen tip, punch-in zooms.
