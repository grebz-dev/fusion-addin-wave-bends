"""Shop heuristics used to limit wave bend parameters.

These are rules of thumb for laser / punch cut relief slots, expressed as
multiples of the material thickness T. They are NOT Fusion sheet metal rules;
tune them here for your process.
"""

# Minimum slot length along the bend line (slot must be clearly longer than T).
MIN_SLOT_LENGTH_T = 2.0

# Minimum bridge (material left between slots). Narrower bridges burn away or tear.
MIN_BRIDGE_T = 1.0

# Minimum distance from each end of the bend line to the first slot.
MIN_END_MARGIN_T = 2.0

# Maximum distance a slot may extend past the bend zone into each flange.
MAX_OVERRUN_T = 3.0

# Material that must remain between the end of a slot and the far edge of a flange.
MIN_FLANGE_REMNANT_T = 1.0

# Recommended defaults (also multiples of T), clamped into the valid range.
DEFAULT_SLOT_LENGTH_T = 6.0
DEFAULT_BRIDGE_T = 1.5
DEFAULT_END_MARGIN_T = 2.0
DEFAULT_OVERRUN_T = 0.5

# Numerical tolerance (cm, Fusion internal units).
EPS = 1e-6
