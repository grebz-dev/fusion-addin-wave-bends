"""Pure-Python wave bend core (no Fusion dependency)."""

from .model import (BendInfo, WaveBendParams, Range, Limits, Issue, Slot, Layout,
                    SHAPE_OBROUND, SHAPE_RECTANGLE, SHAPES)
from .rules import (bend_allowance, slot_width, effective_corner_radius, bend_issues,
                    compute_limits, merge_limits, slot_count, validate,
                    recommended_params)
from .layout import layout_slots, slot_outline
