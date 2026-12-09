"""Plain data types shared by the core and the Fusion adapter.

All lengths are in centimetres (Fusion internal units); angles in radians.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

SHAPE_OBROUND = 'obround'
SHAPE_RECTANGLE = 'rectangle'
SHAPES = (SHAPE_OBROUND, SHAPE_RECTANGLE)

# Patterns. "slots" are wide relief slots across the bend zone. The others are
# thin slits that alternate sides of the bend line and leave oblique (or, for
# offset slits, parallel) straps that twist to form the bend.
PATTERN_SLOTS = 'slots'
PATTERN_SMILE_ARC = 'smile_arc'
PATTERN_SMILE_TRAPEZOID = 'smile_trapezoid'
PATTERN_OFFSET_SLITS = 'offset_slits'
PATTERNS = (PATTERN_SLOTS, PATTERN_SMILE_ARC, PATTERN_SMILE_TRAPEZOID, PATTERN_OFFSET_SLITS)
SLIT_PATTERNS = (PATTERN_SMILE_ARC, PATTERN_SMILE_TRAPEZOID, PATTERN_OFFSET_SLITS)


@dataclass
class BendInfo:
    """Measured properties of one bend."""
    thickness: float          # T
    inner_radius: float       # R (inside bend radius, as built)
    angle: float              # theta, radians
    length: float             # L, length of the bend line
    k_factor: float           # from the sheet metal rule
    relief_width: float = 0.0     # rule bend relief width (0 if none)
    relief_remnant: float = 0.0   # rule relief remnant (0 if none)
    # Depth of the flat material on each side of the bend zone, measured
    # perpendicular to the bend line. None = unknown (no limit applied).
    flange_depth_a: Optional[float] = None
    flange_depth_b: Optional[float] = None


@dataclass
class WaveBendParams:
    """User-facing wave bend parameters.

    slot_length is the length of each cut along the bend line for every
    pattern. bridge, overrun, shape and corner_radius apply to slots only;
    kerf, jog, amplitude, leg_angle, overlap and relief_diameter to slits only.
    """
    slot_length: float
    bridge: float
    end_margin: float
    overrun: float
    shape: str = SHAPE_OBROUND
    corner_radius: float = 0.0
    pattern: str = PATTERN_SLOTS
    kerf: float = 0.0             # slit width
    jog: float = 0.0              # transverse distance between alternating slits
    amplitude: float = 0.0        # how far slit ends diverge from the slit's centre
    leg_angle: float = 0.4363     # trapezoid legs to the bend line (radians, 25 deg)
    overlap: float = 0.0          # longitudinal overlap of neighbouring slits
    relief_diameter: float = 0.0  # stress-relief hole at slit ends (0 = none)


@dataclass
class Range:
    min: float
    max: float

    def contains(self, v: float, eps: float = 1e-9) -> bool:
        return self.min - eps <= v <= self.max + eps

    @property
    def empty(self) -> bool:
        return self.max < self.min


@dataclass
class Limits:
    slot_length: Range
    bridge: Range
    end_margin: Range
    overrun: Range
    corner_radius: Range


@dataclass
class Issue:
    field: str     # parameter name, or 'bend' for bend-level problems
    message: str


@dataclass
class Slot:
    """One slot in the flat bend-local frame.

    s runs along the bend line (0..L); t runs across it from the stationary
    tangent edge (0..BA is the bend zone).
    """
    s0: float
    s1: float
    t0: float
    t1: float
    corner_radius: float

    @property
    def length(self) -> float:
        return self.s1 - self.s0

    @property
    def width(self) -> float:
        return self.t1 - self.t0


# Outline primitives in (s, t):
#   ('line', (s, t), (s, t))
#   ('arc', center (s, t), start (s, t), end (s, t))  -- counter-clockwise
Point2 = Tuple[float, float]


@dataclass
class Layout:
    bend_allowance: float
    slots: List[Slot] = field(default_factory=list)
