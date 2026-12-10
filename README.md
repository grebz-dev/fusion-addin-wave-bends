# fusion-addin-wave-bends

An Autodesk Fusion add-in that adds **wave bends** to sheet metal: a row of
relief slots cut along and across a bend line, so the part can be bent by hand.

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
  optional relief hole at each slit end. The default kerf is 1 T, since most
  shops want a slot at least as wide as the stock; up to 1.5 T is allowed. The
  default overlap gives straps of 1.5 T, and OK stays disabled unless the
  straps are 0.5 to 4 T wide. The dialog shows each bend's strap width and
  angle. `tools/preview_patterns.py` draws all patterns flat in
  `docs/patterns.svg`.

  The dialog measures each bend's thickness, inside radius, angle and length,
  and reads the K factor and relief sizes from the sheet metal rule. It shows
  the bend allowance, the slot count and the allowed range of every parameter.
  OK stays disabled until every value is in range. Each bend is cut as one
  timeline group: Unfold, Sketch, Extrude (cut), Refold.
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

Custom features (preview API) are being evaluated on `claude/wave-bend-custom-feature`:
see [docs/CUSTOM_FEATURE_PLAN.md](docs/CUSTOM_FEATURE_PLAN.md) and the spike add-in in
`spikes/wavecf/`.

The in-Fusion re-solve tests are a script: add `tests/fusion/resolve_harness/`
in Scripts and Add-Ins and run it on the fixture described in
[docs/RESOLVE_PLAN.md](docs/RESOLVE_PLAN.md).

`wavebends/core/` is pure Python. `wavebends/fusion_ops/` and
`wavebends/commands/` are the Fusion adapter and UI.
