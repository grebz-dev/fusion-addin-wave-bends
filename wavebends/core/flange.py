"""Predict the bend a new edge flange will make, before Fusion builds it.

Wave Bend Flange's dialog checks the wave bend settings against these
predictions while preview is off (the flange does not exist yet). OK builds
the flange, measures the real bends and checks again.

All lengths are cm (Fusion internal units); angles in radians.
"""

import math
from typing import Optional

from . import heuristics as H
from .model import BendInfo

# Where the flange height is measured from (FlangeHeightDatumTypes in Fusion).
DATUM_OUTER = 'outer'       # outer virtual sharp (Fusion's default)
DATUM_INNER = 'inner'       # inner virtual sharp
DATUM_TANGENT = 'tangent'   # tangent to the bend
DATUMS = (DATUM_OUTER, DATUM_INNER, DATUM_TANGENT)


def flange_setback(thickness: float, radius: float, angle: float, datum: str) -> float:
    """How much of the flange height the bend takes up, measured from the datum.

    Inner and outer: the virtual-sharp setback, R*tan(theta/2) and
    (R+T)*tan(theta/2). Tangent to bend: R+T at any angle, as Fusion 2707
    builds it (measured at 45, 90 and 135 degrees, with R = T and R != T).
    """
    if datum == DATUM_TANGENT:
        return radius + thickness
    r = radius + thickness if datum == DATUM_OUTER else radius
    half = min(angle, math.pi * 0.999) / 2
    return r * math.tan(half)


def min_flange_height(thickness: float, radius: float, angle: float, datum: str) -> float:
    """Lowest flange height that leaves the flange flat material a wave bend can use."""
    return (flange_setback(thickness, radius, angle, datum)
            + H.MIN_FLANGE_REMNANT_T * thickness)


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
