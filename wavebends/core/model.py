"""Plain data types shared by the core and the Fusion adapter.

All lengths are in centimetres (Fusion internal units); angles in radians.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

SHAPE_OBROUND = 'obround'
SHAPE_RECTANGLE = 'rectangle'
SHAPES = (SHAPE_OBROUND, SHAPE_RECTANGLE)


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
    """User-facing wave bend parameters."""
    slot_length: float
    bridge: float
    end_margin: float
    overrun: float
    shape: str = SHAPE_OBROUND
    corner_radius: float = 0.0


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
