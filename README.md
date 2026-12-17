# <img src="docs/icon.svg" width="48" height="48" alt="" align="top"> fusion-addin-wave-bends

An Autodesk Fusion add-in that adds **wave bends** to sheet metal: a row of
relief slots cut along and across a bend line, so the part can be bent by hand.

![The Wave Bend dialog in Fusion, previewing slots on one bend of a hat bracket whose other three bends already have wave bends.](docs/screenshot.png)

*The Wave Bend dialog previewing obround slots (blue) on one bend of a 2.5 mm
steel hat bracket. The other three bends already carry Slots (back left),
Smile (arc) and Smile (trapezoid) cuts. The dialog shows the measured bend and
the allowed range of each parameter.*

> **Status:** the core is unit-tested, and the add-in has been validated in Fusion
> 2707 (dialog, cut, Auto Wave Bend). See "Validation in Fusion" in
> [docs/PLAN.md](docs/PLAN.md) for results and known limitations.

## Commands

- **Wave Bend** (Sheet Metal panel). Select one or more bend faces, pick a
  pattern, and set its parameters. For **Slots**:
  - slot shape (obround or rectangle, plus a corner radius for rectangles)
  - slot length
  - bridge
  - end margin
  - overrun past the bend zone
  - which flange stays stationary

  The other patterns are thin slits that alternate sides of the bend line, leaving
  straps between neighbouring slits that twist to form the bend (the
  Industrial Origami approach, US 7,152,449, now expired):
  - **Smile (trapezoid)**: a flat middle with angled legs (leg angle)
  - **Smile (arc)**: circular arcs
  - **Offset slits**: straight, overlapping slits

  Slit parameters are slit length, overlap, end margin, kerf (slit width), jog
  (distance across the bend line between alternating slits), amplitude, and an
  optional relief hole at each slit end. The default kerf comes from a cut chart
  by thickness: Hypertherm Powermax45 SYNC, mild steel, 45 A, air (Best Quality),
  in `KERF_TABLE` in `wavebends/core/heuristics.py`. Swap in your own chart there,
  or set it to `None` for a kerf of 1 T. Up to 1.5 T, or the chart kerf if wider,
  is allowed. Each slit is exactly one kerf wide, so cut it as a single pass
  along its centreline rather than as an outline with kerf compensation. The
  default overlap gives straps of 1.5 T, and OK stays disabled unless the
  straps are 0.5 to 4 T wide. The dialog shows each bend's strap width and
  angle. `tools/preview_patterns.py` draws all patterns flat in
  `docs/patterns.svg`.

  The dialog measures each bend's thickness, inside radius, angle and length,
  and reads the K factor and relief sizes from the sheet metal rule. It shows
  the bend allowance, the slot count and the allowed range of every parameter.
  OK stays disabled until every value is in range. Each bend is measured once,
  when it is picked, so more bends can be added while a preview is shown. Picking a
  bend that already has a wave bend opens Edit Wave Bend on it instead (among
  other picks, it is left out with a note). Each bend is cut as one
  timeline group: Unfold, Sketch, Extrude (cut), Refold.
- **Wave Bend Flange** (Sheet Metal > Create panel). An edge flange with a wave
  bend already cut in its bend. Pick straight edges of one sheet metal body and
  set the flange height, angle, direction and height datum; the wave bend
  options below are the Wave Bend dialog's own. Height and angle have drag
  handles at the first picked edge, and the direction a flip arrow. The bare
  flange always previews at once. **Preview (of the wave cuts) is off by
  default**: a flange over several edges, plus an unfold, cut and refold per
  bend, takes a while to compute. With it checked, the cuts are drawn once the
  inputs have been still for 0.8 s, so dragging a handle moves only the
  flange. Hold Ctrl (Cmd) to hide the preview and click picked edges off.
  Until OK, the dialog checks the settings against
  each bend as the flange will make it (rule thickness, radius and K, the
  angle, the edge length); OK builds the flange, measures the real bends and
  cuts them as Wave Bend does, so Edit Wave Bend and Re-solve work on them. If
  any bend can't be cut, the command fails as a whole, so the flange should go
  too (not yet confirmed in Fusion). The sheet the flange is added to
  stays stationary unless "Flip stationary side" is checked. Full-length
  flanges only, for now; it uses Fusion's edge flange API, a Preview API in
  Fusion 2707.
- **Edit Wave Bend** (same panel as Wave Bend, and on the right-click menu of a wave bend's
  features, timeline group or bend faces). Pick the wave bend to change: a face
  of its bend in the canvas, any of its features in the timeline or browser, or
  its entry in the list (named after its timeline group). The chosen bend is
  highlighted in orange, and the dialog opens with its settings; you can change
  anything, including the pattern and the stationary side. OK redraws it in
  place: the Unfold, Sketch and Refold are kept and the cut is rebuilt in the
  same timeline slot, so later features stay attached. One undo step reverts
  it. The cut itself is not previewed.
- New wave bends get timeline groups named "Wave Bend N (pattern)", N unique in
  the design; Edit updates the pattern in names it made.
- **Auto Wave Bend** (checkbox, same panel). Fusion does not allow add-ins to add
  options to native dialogs, so this stands in for an "Add wave bend" checkbox in
  Flange/Bend. While it is checked, finishing a Flange or Bend command that
  creates bends opens Wave Bend with those bends preselected.

- **Re-solve Wave Bends** (button, same panel). *In development on
  `claude/wave-bend-resolve`, not yet run in Fusion.* After bends or flanges
  before a wave bend are edited (width, angle, radius, thickness, flange height,
  or the reference itself), it re-finds each bend, refits the parameters if
  they no longer fit, and redraws the slots in place. It keeps the same four
  features, so references downstream survive. The whole re-solve is one undo
  step. See [docs/RESOLVE_PLAN.md](docs/RESOLVE_PLAN.md).
- **Auto Re-solve Wave Bends** (checkbox, off by default). Runs Re-solve quietly
  after a command changes parameters, sheet metal rules or wave bend health. It
  never runs after Undo/Redo.

The limit factors (multiples of the thickness) are shop heuristics. They are in
`wavebends/core/heuristics.py`.

## Requirements

Fusion with the September 2026 or later API. `BRepBody.getBendFaces` and
`UnfoldFeatureInput` are Preview APIs. Without `getBendFaces`, a geometric
fallback is used.

## Install

Fusion → Utilities → Add-Ins → Scripts and Add-Ins → **+** → choose the
`wavebends` folder → Run.

## Development

```powershell
python -m unittest discover tests
```

The in-Fusion re-solve tests are a script: add `tests/fusion/resolve_harness/`
in Scripts and Add-Ins and run it on the fixture described in
[docs/RESOLVE_PLAN.md](docs/RESOLVE_PLAN.md).

To try code changes without registering the add-in, run
`tools/fusion_dev_reload.py` as a Fusion script after each change. It reloads the
add-in from this folder and keeps its event handlers alive. Don't run the
registered add-in at the same time.

The icons (the add-in's `AddInIcon.svg`, `docs/icon.svg` and the command
buttons' PNGs) are drawn by `tools/make_icons.py`; rerun it after changing it.
It needs Inkscape.

`wavebends/core/` is pure Python. `wavebends/fusion_ops/` and
`wavebends/commands/` are the Fusion adapter and UI.
