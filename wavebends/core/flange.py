"""Predict the bend a new edge flange will make, before Fusion builds it.

Wave Bend Flange's dialog checks the wave bend settings against these
predictions while preview is off (the flange does not exist yet). OK builds
the flange, measures the real bends and checks again.

All lengths are cm (Fusion internal units); angles in radians.
"""

import math
from typing import Optional

from .model import BendInfo

# Where the flange height is measured from (FlangeHeightDatumTypes in Fusion).
DATUM_OUTER = 'outer'       # outer virtual sharp (Fusion's default)
DATUM_INNER = 'inner'       # inner virtual sharp
DATUM_TANGENT = 'tangent'   # tangent to the bend
DATUMS = (DATUM_OUTER, DATUM_INNER, DATUM_TANGENT)


def flange_setback(thickness: float, radius: float, angle: float, datum: str) -> float:
    """How much of the flange height the bend takes up, measured from the datum.

    Exact for 90 degrees; for other angles it uses the virtual-sharp setback
    R*tan(theta/2) (or (R+T)*tan(theta/2) for the outer datum), which is only
    used to bound the overrun, so an estimate is enough.
    """
    if datum == DATUM_TANGENT:
        return 0.0
    r = radius + thickness if datum == DATUM_OUTER else radius
    half = min(angle, math.pi * 0.999) / 2
    return r * math.tan(half)


def predict_flange_bend(thickness: float, radius: float, angle: float, edge_length: float,
                        height: float, k_factor: float, relief_width: float = 0.0,
                        relief_remnant: float = 0.0, datum: str = DATUM_OUTER,
                        base_depth: Optional[float] = None) -> BendInfo:
    """The bend a full-length edge flange on an edge of edge_length will make.

    base_depth: depth of the sheet the flange is added to, perpendicular to
    the edge, if known.
    """
    depth = max(height - flange_setback(thickness, radius, angle, datum), 0.0)
    return BendInfo(thickness=thickness, inner_radius=radius, angle=angle,
                    length=edge_length, k_factor=k_factor, relief_width=relief_width,
                    relief_remnant=relief_remnant, flange_depth_a=base_depth,
                    flange_depth_b=depth)
