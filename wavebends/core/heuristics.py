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

# --- Slit patterns (smiles, offset slits) -----------------------------------
# From US 7,152,449 (Industrial Origami; expired), all as multiples of T unless
# noted: kerf <= 0.3 T; jog (transverse distance between alternating slits)
# <= 1.0 T, preferably ~0.3 T; strap width 0.5..4 T, preferably 0.7..2.5 T;
# strap angle <= 26 degrees to the bend line preferred.
# The patent's kerf assumes very narrow (e.g. fine laser) cuts. Plasma kerf is
# set by the torch, not the stock, so it is not a fixed multiple of T: the
# default kerf comes from a cut chart (KERF_TABLE below) by thickness.
# Up to 1.5 T is allowed, or the chart kerf if that is wider (thin gauges).
MIN_KERF_ABS = 0.005          # cm (0.05 mm): narrowest cut worth modelling
MAX_KERF_T = 1.5

# Kerf width by material thickness, as (thickness, kerf) pairs in cm, from
# Hypertherm Powermax45/65/85/105 SYNC Cut Charts Guide 810500MU rev. 4, p. 53:
# Powermax45 SYNC, mild steel, 45 A, air, standard cartridge, Best Quality.
# Values in between are interpolated; outside the chart the nearest row is used.
# Replace with your own process's chart, or set KERF_TABLE = None to use
# DEFAULT_KERF_T * T instead (e.g. for laser/punch shops wanting slots >= T).
PM45_SYNC_MILD_STEEL_45A = (
    (0.05, 0.11), (0.1, 0.08), (0.15, 0.06), (0.2, 0.06), (0.3, 0.08), (0.4, 0.10),
    (0.6, 0.12), (0.8, 0.13), (1.0, 0.14), (1.2, 0.16), (1.6, 0.16), (2.0, 0.20),
    (2.5, 0.22),
)
KERF_TABLE = PM45_SYNC_MILD_STEEL_45A
MAX_JOG_T = 1.0
MIN_STRAP_T = 0.5
MAX_STRAP_T = 4.0
MIN_LEG_ANGLE_DEG = 10.0
MAX_LEG_ANGLE_DEG = 45.0
MIN_AMPLITUDE_T = 0.25
MAX_AMPLITUDE_T = 4.0
MAX_RELIEF_T = 2.0

DEFAULT_KERF_T = 1.0          # used only when KERF_TABLE is None
DEFAULT_JOG_T = 0.3
DEFAULT_OFFSET_STRAP_T = 1.0  # straight offset slits: jog = kerf + strap
DEFAULT_AMPLITUDE_T = 1.0
DEFAULT_LEG_ANGLE_DEG = 25.0
DEFAULT_SLIT_LENGTH_T = 10.0
DEFAULT_STRAP_T = 1.5
DEFAULT_OFFSET_OVERLAP_T = 3.0
