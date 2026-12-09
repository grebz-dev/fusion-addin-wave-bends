# fusion-addin-wave-bends

An Autodesk Fusion add-in that adds **wave bends** to sheet metal: a row of
relief slots cut along and across a bend line, so the part can be bent by hand.

> **Status:** the core is unit-tested, and the add-in has been validated in Fusion
> 2707 (dialog, cut, Auto Wave Bend). See "Validation in Fusion" in
> [docs/PLAN.md](docs/PLAN.md) for results and known limitations.

## Commands

- **Wave Bend** (Sheet Metal panel). Select one or more bend faces and set:
  - slot shape (obround or rectangle, plus a corner radius for rectangles)
  - slot length
  - bridge
  - end margin
  - overrun past the bend zone
  - which flange stays stationary

  The dialog measures each bend's thickness, inside radius, angle and length,
  and reads the K factor and relief sizes from the sheet metal rule. It shows
  the bend allowance, the slot count and the allowed range of every parameter.
  OK stays disabled until every value is in range. Each bend is cut as one
  timeline group: Unfold, Sketch, Extrude (cut), Refold.
- **Auto Wave Bend** (checkbox, same panel). Fusion does not allow add-ins to add
  options to native dialogs, so this stands in for an "Add wave bend" checkbox in
  Flange/Bend. While it is checked, finishing a Flange or Bend command that
  creates bends opens Wave Bend with those bends preselected.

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

`wavebends/core/` is pure Python. `wavebends/fusion_ops/` and
`wavebends/commands/` are the Fusion adapter and UI.
