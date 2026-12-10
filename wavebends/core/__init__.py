"""Pure-Python wave bend core (no Fusion dependency)."""

from .model import (BendInfo, WaveBendParams, Range, Limits, Issue, Slot, Layout,
                    SHAPE_OBROUND, SHAPE_RECTANGLE, SHAPES, PATTERNS, SLIT_PATTERNS,
                    PATTERN_SLOTS, PATTERN_SMILE_ARC, PATTERN_SMILE_TRAPEZOID,
                    PATTERN_OFFSET_SLITS)
from .rules import (bend_allowance, slot_width, effective_corner_radius, bend_issues,
                    compute_limits, merge_limits, slot_count, validate,
                    recommended_params)
from .layout import layout_slots, slot_outline, layout_cuts
from .slits import (slit_limits, slit_fields, strap_width, strap_angle, slit_count, default_kerf,
                    layout_centerlines)
from .resolve import (BendFingerprint, WaveRecord, Refit, Decision, match_bend, match_score,
                      refit_params, layout_signature, params_from_dict, decide,
                      ACTION_UNCHANGED, ACTION_UPDATE, ACTION_FAIL)
