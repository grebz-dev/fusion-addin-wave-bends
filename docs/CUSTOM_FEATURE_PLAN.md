# Wave bends as Fusion custom features: research, spike and plan

Branch: `claude/wave-bend-custom-feature`, based on `claude/wave-bend-resolve`
(which is based on PR #1). Written in a cloud workspace **without Fusion**: the
pure-Python parts are tested; the spike add-in (`spikes/wavecf/`) has not been run.

## TL;DR

- A custom feature would give each wave bend **one timeline node** with its own
  icon, **Edit Feature** opening our dialog, and its own entries in **Change
  Parameters** (`WaveBend1_slot_length`, ...). That's the UX we want.
- **The catch:** custom *compute* (Fusion calling us to rebuild when something
  upstream changes) is only supported when the custom feature contains **base
  features, sketches and combine features**. Our wave bend is Unfold → Sketch →
  Extrude → Refold. Unfold, Extrude and Refold are outside that list.
- So the plan is a **spike first**: a small separate add-in that tries the
  closest-to-supported shape, **Unfold → Base Feature (cutter body) → Combine (cut) →
  Refold**. Compute only touches the base feature's body (`updateBody`), which *is* a
  supported operation; the open question is whether the Unfold/Refold around it break
  compute. Depending on what the spike shows, we pick one of four designs (below).
- Two 2026 forum reports say custom features **can't be edited in Part designs**,
  only in Hybrid designs. The spike must be run in both.

## What the docs and forums say (Dec 2026)

Sources: the API user manual page "Custom Features" (`CustomFeatures_UM.htm` on
help.autodesk.com/cloudhelp; the `GUID-FA7EF128-…` link didn't load from the cloud
workspace, so this is assumed to be the same page; check it if anything below disagrees), the `CustomFeature*` reference pages,
the "Custom Feature API Preview – Feedback Thread" (84 messages, Jan 2021 – May 2026),
and a 2024 thread on grouping with `setStartAndEndFeatures`.

### Capabilities without compute ("Round Emboss" pattern)

- **Grouping:** one timeline node over a start..end range (`setStartAndEndFeatures`).
  The node can be deleted, suppressed, reordered, renamed and edited, but not expanded.
- **Custom parameters** show in Change Parameters and are deleted with the feature.
  `addCustomParameter(id, name, ValueInput, units, visible)`; `visible` is ignored.
- **Dependencies:** entities the feature depends on; Fusion recomputes the feature when
  they change.
- **Custom named values:** strings for options (pattern, shape, flip).
- **Edit:** `CustomFeatureDefinition.editCommandId`. Fusion runs that command on Edit
  Feature or double-click. The command rolls the timeline to before the feature itself
  (in `activate`), calls `command.beginStep()` so preview aborts don't undo the
  rollback, and restores the marker on execute.
- **Contained features can't be edited in place:** you can't roll to between them.
  Documented workaround: move the features out of the custom feature, move the marker,
  edit, then call `setStartAndEndFeatures` again. *How* to move them out isn't
  documented; the spike tries `setStartAndEndFeatures(None, None)`.

### Custom compute

- Supported **only** for features made of base features, sketches and combines;
  "should not be used for any other cases and will likely fail".
- Fires when a dependency changes or a custom parameter is edited.
- During compute the model is rolled back to its state at creation. You may only:
  modify **base feature bodies**, **edit sketch contents**, and **change parameters
  owned by the feature**. Replace geometry (`baseFeature.startEdit()` →
  `updateBody(old, new)` → `finishEdit()`) rather than delete and recreate, so
  downstream face/edge references survive; `BRepBodyDefinition.associativeID` keeps IDs stable.
- Failures are reported through `computeStatus` with a small set of predefined messages.

### Known problems (forum)

| Problem | Reported | Consequence for us |
|---|---|---|
| Compute fires during creation and preview, repeating work | 2021 | Guard with a "creating" flag; keep compute cheap. |
| Adding a dependency fires compute and can void the entity; workaround: roll back, add, roll forward | 2022 | Our dependency is a *folded* bend face that the unfold consumes. The spike tests both "add on input" and "add rolled back". |
| Dependencies can't be removed, only added or changed | 2021 | Re-picking a bend must *change* `DEP_BEND`, not add a new one. |
| `InternalValidationError: face` and leftovers on undo/delete, depending on creation order; workaround: create the empty custom feature first, add features, then `setStartAndEndFeatures` | 2022 | The spike tests both orders. |
| Grouping all sub-features made "the model not change" (no answer) | 2024 | Spike S1 checks that the cut really happens. |
| Combine across components puts the feature in the target's component and breaks the custom feature | 2021, 2024 | Keep everything in the sheet metal body's component. |
| `CustomFeatureParameters.itemById` throws instead of returning None | 2022 | Wrap it. |
| Unitless/boolean parameters awkward (`createByReal` + "pcs" hack) | 2021 | Options go in named values, not parameters. |
| **Custom features can't be edited in Part designs (no Edit Feature, double-click does nothing); Hybrid works** | May 2026, two users | Possibly a blocker. Spike S7. |
| Autodesk staff: the API is an experiment, new work "has not been prioritized" | feedback thread, c. 2022 | Preview may change or stall. Keep the timeline-group path working. |
| Add-in not loaded: name kept, generic icon, warning; non-compute features still rebuild with standard logic, compute ones don't | docs | Without the add-in, design A/B degrade to "today's behaviour"; C freezes the cutter. |

## Mapping a wave bend onto a custom feature

| Wave bend piece | Custom feature piece |
|---|---|
| Unfold, cut, Refold (today: timeline group) | contained features, `setStartAndEndFeatures(unfold, refold)` |
| `slot_length`, `bridge`, `end_margin`, `overrun`, `corner_radius`, slit lengths, `leg_angle` | custom parameters `WaveBend<n>_<field>` (lengths in the design's units, `leg_angle` in deg). Only the fields of the chosen pattern. |
| pattern, shape, flip, record JSON (fingerprint, signature, version) | custom named values |
| the bend (inner face) and stationary face | dependencies `bend`, `stationary` |
| Wave Bend dialog | create command, and the same dialog as the edit command |
| Re-solve (branch `claude/wave-bend-resolve`) | compute (designs B, C) or notification + re-solve (design A) |

## The four designs

**A. Group + notify.** Contents stay Unfold → Sketch → Extrude → Refold. Compute does
nothing to the model; it fires a custom event, and a command then runs the existing
re-solve (`resolve_ops.resolve_one`) after ungrouping, and regroups. This replaces
Auto Re-solve's signature heuristic with an exact trigger: the dependency changed or a
custom parameter was edited. *Needs:* ungroup/regroup to work, and the deferred command
to run after compute. *Risk:* undo gets two steps per edit (the edit, then the re-solve).

**B. Group + compute on a base-feature cutter (spike default).** Contents: Unfold →
Base Feature (cutter body built in the flat frame) → Combine (cut) → Refold. Compute
measures the folded bend through the dependency, refits the params, builds the cutter
with `TemporaryBRepManager` (`core/cutter.py` boxes and cylinders), and `updateBody`.
Fusion re-runs the Unfold/Combine/Refold natively after that. Slot count changes need no
re-pointing: the combine references the base body, not profiles. *Needs:* compute to
tolerate Unfold/Refold in the group; Combine cut to work on an unfolded sheet metal
body; the cutter to follow the bend. *Risk:* unsupported territory.

**C. Supported-only: wrapped cutter, no unfold.** Contents: Base Feature → Combine.
The cutter is built *already bent*: each cut is wrapped onto the bend
(`r ∈ [R−ε, R+T+ε]`, angle `φ = t / (R + K·T)` across the bend zone, flat prisms in
the overrun), with `BRepBodyDefinition`. This is exactly the supported compute case.
*Cost:* straight edges map to axial lines and circular arcs, which is exact, but outline
arcs crossing the bend zone (obround ends, smiles) become general curves on the
cylinder, which need fitted NURBS. Flat patterns then show slightly approximated ends.
Worth it only if B fails.

**D. Status quo.** Timeline group + Re-solve / Auto Re-solve (`claude/wave-bend-resolve`).
Always kept working, because custom features are preview and add-in-dependent.

Decision tree after the spike:

```
S1 create works?                       no  -> D (report to Autodesk forum)
S4/S5 compute fires and B updates the cut correctly, healthy?   yes -> B
    else S6: ungroup/regroup works and the deferred re-solve runs?  yes -> A
        else -> C (prototype wrapped cutter) or stay on D
S7 edit broken in Part designs?  -> whichever design: keep the toolbar "Edit Wave Bend"
                                    command as a fallback that works without Edit Feature.
```

## The spike add-in (`spikes/wavecf/`)

A separate add-in, so it can't disturb the real one. It loads `wavebends/core` and
`wavebends/fusion_ops` under a private module name. It uses the same `core/cutter.py`
(boxes and cylinders, unit-tested to match the sketch outlines exactly for slots,
offset slits and trapezoid smiles; arc smiles aren't supported in the spike).

Install: Scripts and Add-Ins → Add-Ins → **+** → `spikes/wavecf` → Run. Commands appear
in Utilities → Add-Ins: **Wave Bend CF: Create** and **Wave Bend CF: Report**. Everything
logs to the Text Commands window and `spikes/wavecf/spike_log.txt` (git-ignored).

Create dialog options, so each variant is one click:

- **Mode:** `compute` (design B) or `notify` (design A, ungroup/re-solve/regroup).
- **Pattern:** slots, offset slits, trapezoid smiles.
- **Creation order:** `features-first` (doc sample) or `empty-first` (forum workaround).
- **Dependencies:** `input` (on the create input) or `rollback` (added after creation with
  the marker rolled back before the unfold).

Use the fixture from `docs/RESOLVE_PLAN.md` (user parameters `thk`, `bend_r`, `width`,
`flange_h`, `flange_ang`). Make two copies: one **Part** design, one **Hybrid** design.

| # | Test | Record |
|---|---|---|
| S1 | Create, compute mode, slots, features-first, input deps | One node? Slots cut (body and flat pattern)? Health of node and contents? How many COMPUTE lines during create? Dependencies valid (Report)? |
| S2 | S1 with empty-first | Same; any `InternalValidationError`? Does undo leave leftovers? |
| S3 | S1 with rollback deps | Do dependencies survive, and still point at the folded bend? |
| S4 | Change Parameters: `WaveBend1_slot_length` | Does COMPUTE fire? `marker=` in the log (is the model folded at compute)? `bend dependency … geometry=Cylinder`? Cut updated, healthy? |
| S5 | Upstream: `width` 100→140, `flange_ang` 90→45, `thk` 1.5→3 mm | Compute fires? Refit logged? Unfold/Combine/Refold healthy? Slots centred and the right count? |
| S6 | S4–S5 in notify mode | Does `setStartAndEndFeatures(None, None)` ungroup? Does the deferred re-solve run and regroup? Undo steps per edit? |
| S7 | Double-click / Edit Feature, Part vs Hybrid | Does EDIT open? Change slot length + flip; marker restored? |
| S8 | Save, close, reopen; Compute All. Then stop the add-in and reopen | Compute fires after reopen? Without the add-in: warning, icon, does it still rebuild? |
| S9 | Undo/redo of create and of each edit | One step each? Any leftovers? |
| S10 | Compare with a sketch-based wave bend (same bend, same params) | Flat pattern / DXF slot outlines identical? |
| S11 | Delete the node; suppress it | All four features go / are suppressed? |
| S12 | Two spike features, edit the first bend upstream | Both recompute, in order, healthy? |

Log lines to look for: `COMPUTE #n`, `bend dependency: … geometry=…`, `updateBody
returned …`, `ungroup via … `, `regroup -> …`, `compute status report: …`, `EDIT …`.

**Unverified API shapes the spike probes** (each logs what worked):
`customNamedValues` (`addOrSetValue`, `id(i)`, `value(id)`), `CustomFeature.features`,
`computeStatus.statusMessages`, ungroup via `setStartAndEndFeatures(None, None)`, and
`customFeatures.createInput` with one argument.

## Implementation plan (after the spike picks a design)

Common to A and B:

- **P1 Definition and registration.** `wavebends/custom_feature/definition.py`:
  `CustomFeatureDefinition.create('grebz_wavebend', 'Wave Bend', resources)`, set
  `editCommandId`, hook compute. Registered in `commands/__init__.start()` before the
  Wave Bend command; handlers kept alive in a module list.
- **P2 Create path.** The Wave Bend command's execute builds the contents per bend, then
  the custom feature: parameters for the pattern's fields (`core.resolve.param_fields`),
  named values, dependencies, `setStartAndEndFeatures`. One custom feature per bend, so
  multi-bend selection gives several nodes in one undo step. Keep a config switch
  `USE_CUSTOM_FEATURE` so D stays one flag away.
- **P3 Cutter (B only).** Replace the box/cylinder union with exact prisms from
  `core.layout_cuts` outlines via `BRepBodyDefinition` (planar caps, planar/cylindrical
  walls, `associativeID` per face). That covers arc smiles, and gives stable face IDs.
  Keep `core/cutter.py` as the fast path if timing matters.
- **P4 Compute** (B) / **notification** (A). Shared function `refresh(cf)`:
  dependency → `bend_analysis.analyse(stationary_face=…)` → `core.refit_params` →
  write refit params back to the custom parameters → new cutter (B) or
  `resolve_ops.resolve_one` (A). Report failures through `computeStatus`. Cache the
  layout signature in the record named value; skip `updateBody` when unchanged.
- **P5 Edit command.** Reuse the Wave Bend dialog in an "edit" mode: prefill from
  parameters and named values; preselect the dependency; on execute write expressions
  (so user formulas survive) and named values. Re-picking the bend: change the
  `bend`/`stationary` dependencies (they can't be removed) and re-point the unfold
  (ungroup → `setUnfoldBends` → regroup). Also a toolbar **Edit Wave Bend** command that
  takes a selected node, in case Edit Feature stays broken in Part designs.
- **P6 Migration.** Wave bends made as timeline groups (PR #1 and the re-solve branch)
  get a **Convert to custom feature** command: find them with
  `records.find_wave_bends`, build the custom feature around the existing four features
  (design A), or replace Sketch+Extrude with Base+Combine (design B, needs a re-solve).
- **P7 Tests.** Pure: param ↔ custom parameter mapping, named value encoding, record
  versions. Fusion: extend `tests/fusion/resolve_harness` with a custom-feature mode
  (same scenarios, plus S7–S9).

C would add **P3c**: `core/wrap.py` (pure), mapping `(s, t)` outlines onto the bend
with `φ = t / (R + K·T)` and flat overrun prisms, fitted NURBS for curved outline
segments, unit-tested by sampling; and a `BRepBodyDefinition` builder.

## Risks and open questions

- Preview API on top of preview API (Unfold/Refold/`getBendFaces` are preview too).
  Autodesk's docs advise against distributing programs that use preview APIs.
- Edit Feature in Part designs (May 2026 reports). Unknown whether this is fixed or a
  design-type restriction.
- In design B, the combine cut runs on an unfolded body; whether Fusion's flat pattern
  treats a Combine cut like an Extrude cut is untested (S10).
- Compute performance: unioning many primitives with `TemporaryBRepManager` on every
  recompute. A 100 mm bend has about 8 slots, which means about 40 primitives. P3's
  prism builder makes one prism per cut instead.
- Without the add-in, B keeps the last cutter body (base features are static), so the
  part still looks right but won't follow upstream edits. That's acceptable, and it's
  documented.

## Handoff checklist

1. `git fetch && git checkout claude/wave-bend-custom-feature`.
2. `python -m unittest discover tests`: 74 tests (66 from the re-solve branch, 8 for
   `core/cutter.py`).
3. Build the fixture as a Part design and as a Hybrid design.
4. Load `spikes/wavecf` (not the main add-in, or load both; the IDs don't collide).
5. Run S1–S12 and paste `spike_log.txt` excerpts into the "Spike results" section below.
6. Pick a design using the decision tree; then implement P1–P7.

## Spike results

_Not run yet._
