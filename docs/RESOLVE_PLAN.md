# Re-solving wave bends after timeline edits

Branch: `claude/wave-bend-resolve`, based on `claude/fusion-wave-bends-addin-229c06` (PR #1).
Status: **written in a cloud workspace without Fusion.** The pure-Python core is
unit-tested. Nothing under `fusion_ops/` or `commands/` in this branch has run in
Fusion yet. The "Handoff checklist" at the end lists what to run, and in what order.

## Problem

A wave bend is four timeline features, grouped: **Unfold → Sketch → Extrude (cut) → Refold**.
The sketch holds fixed, unconstrained geometry that was computed from the bend as it
was measured when the command ran. So when anything upstream changes, the slots are
stale or broken:

| Upstream edit | What happens today |
|---|---|
| Flange **distance** (depth) only | Usually fine. The bend zone doesn't move relative to the stationary face. The overrun limit may now be violated (shallow flange). |
| Flange **width** / bend **length** L | Slots stay where they were. They're no longer centred, can run past the bend ends, and the count is wrong. |
| Bend **radius** R, **thickness** T, **K** (rule) | BA = θ(R + K·T) changes, so slots no longer cover the bend zone, or overrun into the flange too far. T also changes the cut depth (1.05·T symmetric). |
| Bend **angle** θ | BA changes. A large change can also move the stationary face. |
| Flange **position**, or which edge it's on | The stationary face reference or the unfold's bend faces can be lost, so the Unfold/Sketch/Extrude go into error (red). |
| A new bend added before the wave bend | Topology naming usually survives, but the unfold may now pick the wrong bend. |

## What Fusion gives us (checked against the API docs, Dec 2026)

- `UnfoldFeature.setUnfoldBends(...)` (Preview) changes which bends an *existing*
  unfold opens. `UnfoldFeature.stationaryFace` (Preview) is read/write. Both need
  the marker **immediately before** the unfold: `unfold.timelineObject.rollTo(True)`.
  `UnfoldFeature.bendFaces` returns the resolved per-bend face groups.
  `unfold.refoldFeature` gives the paired refold.
  - **Unverified:** the argument list of `setUnfoldBends`. The doc page wouldn't load.
    `fusion_ops/resolve_ops.py::_set_unfold_bends` tries `(False, faces)`, then
    `(faces,)`, and logs which one worked. **Check this first in Fusion.**
- `ExtrudeFeature.profile` is read/write, and `setSymmetricExtent(distance, isFullLength)`
  redefines the extent. Both need the marker immediately before the extrude.
- `Sketch.redefine(planarEntity)` / `Sketch.referencePlane` re-attach a sketch to a new face.
- **Custom Features were considered and rejected.** Custom *compute* is only supported for
  features made of base features, sketches and combines; the docs say other cases
  will likely fail, and ours has Unfold/Extrude/Refold. A custom feature without compute
  would only give grouping and an Edit command, which a timeline group already gives us.
  We could revisit it for a nicer "Edit Wave Bend" later.
- There is **no "timeline recomputed" event.** The closest we have is
  `ui.commandTerminated`, which fires after every command, including Edit Feature and
  Change Parameters.

## Design

### 1. Record what each wave bend *is*, not just its geometry

`core/resolve.py::WaveRecord` (JSON, versioned) is stored as an attribute on the **Unfold**:

```
{ "version": 1, "wave_id": "<uuid>", "params": {...WaveBendParams},
  "flip": false,
  "fingerprint": { axis, axis_point, radius, mid, length, angle, thickness },
  "signature": "<hash of the rounded cut layout>" }
```

The Sketch, Extrude and Refold each get a small `member` attribute (`wave_id` and `role`),
so `design.findAttributes('grebz_wavebends', ...)` finds all four.
**Wave bends made by PR #1** only have a `params` attribute on the sketch. They're adopted
by position in the timeline (unfold = sketch−1, extrude = sketch+1, refold = sketch+2,
types checked), and a record is written on the first re-solve.

### 2. Re-solve one wave bend in place (no delete/recreate)

Editing in place keeps the four features' identities, so downstream features that
reference faces of the refolded body keep their references. Steps, in
`fusion_ops/resolve_ops.py::resolve_one`:

1. Roll to **before the Unfold**. The body is now in its pre-wave-bend, folded state.
2. **Find the bend.** Try, in order:
   a. `unfold.bendFaces`, if still valid;
   b. the stored entity token;
   c. **geometric match**: score every bend on the body against the stored fingerprint
      (`core.resolve.match_bend`: axis direction, distance to the old axis/mid point
      normalised by bend length, radius change). Reject if nothing is close.
3. **Find the stationary side.** Prefer `unfold.stationaryFace` if it's valid, and pick
   the tangent edge that borders it. Otherwise use the stored `flip`.
   (`bend_analysis.analyse(face, flip, stationary_face=...)`. This also fixes a latent bug:
   `flip` was relative to "the longer tangent edge", which is ambiguous when both are equal.)
4. Measure a new `BendInfo`. **Refit the params** (`core.resolve.refit_params`): if
   they're still valid, keep them. Otherwise clamp each field into its new range in a
   fixed order. If they're still invalid, fall back to recommended values for the same
   pattern and shape, and report every changed field.
5. Compute the new layout signature. **If it equals the stored one, and all four
   features are healthy, and the bend was found by (a) or (b), do nothing.**
6. If the bend faces or stationary face changed, call `setUnfoldBends` and/or set
   `stationaryFace` (the marker is already before the unfold).
7. Roll to **after the Unfold**. Redraw the sketch: delete every curve, then draw the new
   cuts in the same `(s, t)` → model frame (the stationary face doesn't move during the
   unfold, so the frame measured in step 4 is still valid). If the sketch's plane face
   was lost, `redefine` it onto the stationary face found by probing.
8. Roll to **before the Extrude**. Set `profile` to all the new profiles. Re-set the
   symmetric extent to 1.05·T.
9. Roll back to where the marker was (normally the end). Write the updated record.

If any step raises, the wave bend is reported as failed and the marker is restored.
There is **no automatic delete-and-recreate fallback**: it would silently break
downstream references. The report tells the user to delete the group and re-run Wave Bend.

### 3. Triggers

**Undo matters.** Undo and Redo are commands too. If Auto Re-solve ran after an
Undo, it would edit the model and wipe the redo stack, so undo/redo only refresh the
baseline signature. Our own commands do the same (after Wave Bend creates a new wave
bend, the timeline count changes, but nothing needs re-solving).


- **Re-solve Wave Bends** (button, Sheet Metal → Modify). Runs inside a command's
  `execute`, so the whole re-solve is **one undo step**. Shows a summary: unchanged,
  updated (with any param changes), failed.
- **Auto Re-solve** (checkbox, off by default, remembered in `settings.json`).
  After any completed command that isn't ours (and isn't in a short ignore list), it
  takes a cheap **design signature**: the expressions and values of every parameter,
  the timeline count, and the health of the wave bend features. It does that
  *without rolling the timeline*. Only if the signature changed since the last
  re-solve does it fire a custom event that runs the Re-solve command quietly. This
  keeps undo from filling with no-op entries. Edits that change only a reference
  (re-picking an edge) don't change parameters. They're caught when a feature goes
  unhealthy, or by running the button manually.

## Code layout (new and changed in this branch)

```
wavebends/core/resolve.py           pure: WaveRecord, BendFingerprint, match_bend,
                                    refit_params, layout_signature, decide
wavebends/fusion_ops/records.py     attributes: write/read records, find wave bends, adopt PR #1 ones
wavebends/fusion_ops/resolve_ops.py the in-place re-solve (steps 1-9), design signature
wavebends/fusion_ops/bend_analysis.py  + stationary_face option, + fingerprint()
wavebends/fusion_ops/wave_cut.py    writes records, draw_cuts() reused by re-solve
wavebends/commands/resolveWaves/    Re-solve Wave Bends button
wavebends/commands/autoResolve/     Auto Re-solve checkbox and watcher
tests/test_resolve.py               unit tests for core/resolve.py
tests/fusion/resolve_harness.py     Fusion script: edit params, re-solve, assert
```

## In-Fusion test plan (`tests/fusion/resolve_harness/`)

Fixture (build it once by hand, then save it as `wavebend-resolve-fixture.f3d`):

- Sheet metal rule: thickness 1.5 mm, bend radius 1.5 mm. Rule values can't reference user
  parameters (Fusion rejects `thk` as an expression), so the harness edits the active rule's
  thickness and bend radius directly when there's no `thk` / `bend_r` user parameter.
- Base flange: a sketch rectangle `width` × 60 mm, with `width` a user parameter (100 mm).
- One edge flange on a long edge: height `flange_h` (30 mm), angle `flange_ang` (90 deg).
- Then run Wave Bend on that bend (slots, defaults). Add a second wave bend with a smile pattern
  on a second flange if you can; it covers the slit path too.

The harness (Scripts and Add-Ins → run, with the fixture open) does, for each scenario:
set the user parameter → re-solve → assert → restore.

| # | Scenario | Expect |
|---|---|---|
| 1 | No change | every wave bend `unchanged`, no timeline edits |
| 2 | `width` 100 → 140 mm | `updated`; count goes up; slots centred (margins equal ±0.01 mm) |
| 3 | `width` 100 → 40 mm | `updated`; count goes down, or params clamped and reported |
| 4 | `flange_h` 30 → 8 mm | overrun clamped (flange remnant), reported |
| 5 | `flange_ang` 90 → 45 deg | BA shrinks; slot width = BA + 2·overrun |
| 6 | `flange_ang` 90 → 135 deg | same, the other way |
| 7 | `bend_r` 1.5 → 4 mm | BA grows; slots still cover the zone |
| 8 | `thk` 1.5 → 3 mm | limits in T rescale; cut depth 1.05·T; refit reports changes |
| 9 | Undo after 2 | one undo step restores both the parameter state and the slots |
| 10 | Suppress, then unsuppress the edge flange | the wave bend reports `failed` while suppressed, and `updated`/`unchanged` after |

Assertions after each scenario (from the model, not from our own record):

- All four features `healthState == HealthyFeatureHealthState`.
- Roll to before the unfold, re-measure the bend, recompute `layout_cuts`, and check that
  every sketch curve endpoint is within 1e-4 cm of an expected primitive point.
- `extrude.profile` count ≥ number of cuts.
- The marker is back at the end.

The harness writes a pass/fail table to the Text Commands window and to
`tests/fusion/resolve_harness/last_run.txt` (git-ignored).

## Handoff checklist (for running on a Windows/Mac machine with Fusion)

1. `git fetch && git checkout claude/wave-bend-resolve`, then point Fusion's add-in at `wavebends/`.
2. `python -m unittest discover tests` should pass: 66 tests (30 from PR #1, 29 for
   `core/resolve.py`, 7 mock tests of `resolve_ops` control flow). The Fusion harness
   isn't part of this run.
3. Load the add-in. Check that Re-solve Wave Bends and Auto Re-solve appear in Sheet Metal → Modify.
4. **Verify the unknowns** (the Text Commands log shows `Wave Bends:` lines):
   - which `setUnfoldBends` argument form worked (scenario 10 exercises it);
   - (answered, see Validation) the extrude profile and sketch redraw questions.
5. Build the fixture, add `tests/fusion/resolve_harness/` as a script in Scripts and Add-Ins,
   run it, and fix anything that fails. Set `FLANGE_FEATURE_NAME` at the top of the script
   if your edge flange isn't called `Flange1`.
6. Try Auto Re-solve with a hand edit of a flange (double-click → change distance → OK).
   Check that exactly one extra undo step appears, and none on view or selection commands.
7. Record the findings in the "Validation" section below and in PR notes.

## Validation

Fusion 2707.1.23, December 2026. Fixture built through the API as above, with a slot wave bend
on `Flange1` and a smile (arc) wave bend on a second 20 mm flange. Harness result:

| # | Scenario | Result |
|---|---|---|
| 0 | Fixture geometry | pass |
| 1 | No change | pass (both `unchanged`) |
| 2 | `width` 100 → 140 mm | pass |
| 3 | `width` 100 → 40 mm | pass (smile `end_margin` clamped and reported) |
| 4 | `flange_h` 30 → 8 mm | pass |
| 5, 6 | `flange_ang` 45 / 135 deg | pass |
| 7 | bend radius 1.5 → 4 mm (rule) | pass |
| 8 | thickness 1.5 → 3 mm (rule) | pass (limits rescale; clamps reported) |
| 9 | Undo after 2 | not scripted (the command ends in a message box); check by hand |
| 10 | Suppress edge flange | skipped: the API refuses the suppression because the unfold would lose its references; check by hand in the UI |

Each re-solve takes about 1 s per edit for two wave bends. The timeline is fully healthy afterwards.

Fixes this required:

- **Stale B-rep when rolling forward.** Rolling the marker from before one wave bend's unfold
  straight to before the next one measured a 2.5 mm, 0° fragment of a 100 mm bend. Rolling
  back from the end is correct, so `resolve_one` (and the harness check) moves to the end first.
- **`Sketch.referencePlane`** raises for a face-based sketch unless the marker is before the
  sketch. The plane check now happens there; the redraw still happens just after the sketch.
- **Cut profiles can't be re-pointed.** Clearing the sketch loses the extrude's profile
  reference, and Fusion then rejects any new `profile` (`InternalValidationError: curProfile`),
  for a collection, a list or a single profile. Re-solve now deletes the cut extrude and adds an
  equivalent one in the same timeline slot (same name, depth and participant body).
- While the first wave bend re-solves, the second one reports "features were unhealthy" for a
  moment. It then updates and ends healthy.

Still open: the `setUnfoldBends` argument form (only reached when the unfold's own
references are lost), and the Auto Re-solve undo behaviour (step 6 of the checklist).

## Open questions / later

- `setUnfoldBends` signature (see above).
- Can we avoid rolling the timeline for the no-change check? We could store a hash of the
  bend's *folded* face geometry on the refold result. The slots break that face, though.
- A custom feature with only grouping and Edit, for a proper "Edit Wave Bend" dialog.
- Multi-body/multi-component designs: the records are per component; the harness uses one body.
