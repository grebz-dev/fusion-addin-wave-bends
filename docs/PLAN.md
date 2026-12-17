# Wave Bends add-in: design plan

## Goal

Add **wave bends** to Fusion's sheet metal environment. A wave bend is a row of
relief slots cut along a bend line, and across it, so the part can be bent by
hand or on a light brake. The bend zone is weakened to a series of narrow
bridges. The add-in exposes the slot parameters. It limits and validates them
against the material thickness, the actual bend radius and angle, and the active
sheet metal rule.

## Research findings

| Question | Finding | Consequence |
|---|---|---|
| Can an add-in add a checkbox to the native Flange/Bend dialog? | No. Command inputs and events are only available on custom commands, and inputs cannot be added dynamically to a native dialog (Autodesk forum answers). | We approximate it (see "Flange integration"). |
| How do we find bends? | `BRepBody.getBendFaces()` → `(ok, innerFaces[], outerFaces[])`, index-matched. **Preview**, Sept 2026. | Used when present. Otherwise fall back to pairing coaxial cylindrical faces whose radii differ by T. |
| Where are T, R and K? | `Component.activeSheetMetalRule`: `thickness`, `bendRadius` (`SheetMetalRuleValue`, `.value` in cm), `kFactor` (float 0..1), `reliefWidth`, `reliefDepth`, `reliefRemnant`, `gap`. There is no per-body rule in the API. | T and R are **measured from the bend geometry** (flanges can override the radius). The rule supplies K and the relief width. |
| How can we cut across a bend? | `UnfoldFeatures.createInput(stationaryFace)`, `isUnfoldAllBends=False`, `bendFaces=[...]` (**Preview**, Sept 2026). `RefoldFeatures.createInput(unfoldFeature)`. Cuts made in a `FlatPattern` do not reach the folded body. | Per bend: **unfold → sketch → extrude-cut → refold**. This is Fusion's own manual workflow, and it stays in the timeline. |
| Flat length of the bend zone | Bend allowance `BA = θ·(R + K·T)`. | Slots are laid out in a flat, bend-local frame. |

## Geometry approach

For each selected bend:

1. **Analyse** the inner cylindrical face. This gives R (its radius), T (outer
   radius minus inner radius), θ (the arc edge length divided by R), and the two
   straight *tangent edges*. One tangent edge (the user can flip which) and the
   planar face on its far side become the **stationary face**. The edge gives the
   origin `P0`, the direction along the bend `e`, the bend length `L`, and `u`, the
   in-plane direction from the stationary flange into the bend.
2. **Lay out** the slots in a flat frame `(s, t)`: `s` runs along the bend line
   (`0..L`), and `t` runs across it from the tangent edge (`0..BA`). This step is
   pure Python and unit-tested.
3. **Unfold** that bend about the stationary face. The stationary face does not
   move, so the flat bend zone lies in its plane at `P0 + s·e + t·u`.
4. **Sketch** the slot outlines on the stationary face (re-found by geometry if
   the reference did not survive the unfold). **Cut** through the thickness,
   with `participantBodies` limited to the sheet metal body.
5. **Refold**. Group the sketch, unfold, cut and refold in the timeline, and
   store the parameters as attributes on the sketch.

## Parameters and limits

Every parameter is a length. Each limit is derived per bend; with several bends
selected, the dialog enforces the strictest. `ValueCommandInput` has no min or
max, so `validateInputs` enforces the limits and a live text box shows the
allowed ranges.

| Parameter | Meaning | Min | Max |
|---|---|---|---|
| Slot length | along the bend line | `max(2T, 2·corner radius)` | `L − 2·end margin` |
| Bridge | material left between slots | `max(T, rule relief remnant)` | `L / 2` |
| End margin | from each end of the bend to the first slot | `max(2T, rule relief width)` | `(L − slot length) / 2` |
| Overrun | how far each slot extends past the bend zone into each flange | `0` (the slot always covers `BA`) | `min(3T, flange depth − T)` |
| Corner radius | rectangle shape only | `0` | `min(slot length, slot width) / 2` |
| Shape | obround or rectangle | | |
| Flip side | which flange is stationary | | |

The slot count is derived as `n = floor((L − 2·margin + bridge) / (slot + bridge))`
and must be at least 1. The pattern is centred, so any leftover length goes into
the two end margins. Validation also rejects T ≤ 0, R < 0, θ outside (0, π],
and K outside [0, 1].

The factors (1·T, 2·T, 3·T) are **shop heuristics** for laser or punch cutting.
They live as named constants in `core/heuristics.py`. They are not Fusion rules.

## Flange integration (closest to "a checkbox in the Flange dialog")

- A **checkbox control, "Auto Wave Bend"**, in the Sheet Metal panel. While it is
  checked, a `commandStarting` / `commandTerminated` listener watches native
  commands whose ID matches Flange or Bend (Unfold, Refold and Unbend are
  excluded). The listener snapshots the bend geometry before and after. If new
  bends appear, it opens the Wave Bend dialog with them preselected, and the
  user confirms or cancels.
- **Wave Bend Flange** (Sheet Metal > Create): a wrapper command that builds the
  flange through `FlangeFeatures.createEdgeFlangeInput` (Preview API) and cuts its
  bends in the same command. It re-implements a subset of the flange dialog:
  full-length edges, height, angle, direction and height datum (no width types
  or rule overrides yet). The wave bend inputs are shared with Wave Bend
  (`waveBend.entry.add_param_inputs`). Preview starts off; until OK, the bends
  are predicted (`core/flange.py`) from the rule and the flange settings.
  Before the flange is built, a point on the sheet next to each edge is kept
  (`flange_ops.base_point`), and the new bend's stationary side is the flange
  nearest it (`bend_analysis.flip_toward`): both tangent edges are as long, so
  `flip` alone is ambiguous. Checked in Fusion 2707 on a 2.5 mm steel plate
  with two edges flanged: the prediction matched the measured bends, all
  features healthy.

## Code layout

```
wavebends/
  core/            pure Python, no adsk import, unit-tested
    heuristics.py  limit factors
    model.py       BendInfo, WaveBendParams, Slot dataclasses
    rules.py       bend allowance, limits, validation, defaults
    layout.py      slot placement and outlines in the (s, t) frame
  fusion_ops/      thin Fusion adapter
    bend_analysis.py   face → BendGeometry (+ fallback without getBendFaces)
    wave_cut.py        unfold → sketch → cut → refold → group
    ui_util.py         panel lookup with fallback
  commands/
    waveBend/      the Wave Bend command dialog
    waveFlange/    Wave Bend Flange (edge flange + wave bend)
    autoWave/      the Auto Wave Bend checkbox and flange watcher
tests/             unittest for core/
```

## Validation in Fusion (version 2707, December 2026)

Checked on a user sample part and on a test bracket built through the API.

| Item | Result |
|---|---|
| Panel IDs | `SheetMetalModifyPanel` exists, and both controls appear there. |
| Native Flange command ID | `FusionSheetMetalFlangeCommand`, matched by the substring rule. |
| `RefoldFeatures.createInput(unfold)` | Works as written. |
| Bend measurement | T, R, θ, L and BA match the hand calculation exactly (2.5 mm steel, 90°). |
| Unfold → sketch → cut → refold | Healthy on 90° and 45° bends, both flip sides, obround and rectangle, and several bends in one run. |
| Dialog OK / Cancel | Both work after the fixes below. |
| Auto Wave Bend | A native Flange opens Wave Bend with the new bends preselected. |

Fixes this required:

- `getBendFaces` returns ok with **no** bends on converted bodies, and on bodies
  that already have wave slots. The geometric fallback now runs on an empty result too.
- The side edges of a bend are often trimmed NURBS curves, so the angle is taken
  from the tangent-line radials instead.
- The preview's slots break the bend's tangent edges, so measuring during
  `validateInputs` failed and OK stayed disabled. Bends are now measured on
  selection and flip changes, and at cut time.
- Cancelling a preview that created timeline groups crashed Fusion once. The
  preview no longer groups, and it no longer keeps its result for OK; execute redoes the cut.
- The slot sketches are hidden after the cut.

Known limitations:

- Existing holes or cutouts near the bend are not detected. A slot can merge with one.
- Flange depth is a vertex-projection estimate.
