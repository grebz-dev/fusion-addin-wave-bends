"""Draw every wave bend pattern's flat cuts to an SVG, for a quick visual check.

Usage: python tools/preview_patterns.py [out.svg]
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'wavebends'))

import core  # noqa: E402

T = 0.15875   # 1/16 in, cm
BEND = core.BendInfo(thickness=T, inner_radius=T, angle=math.pi / 2, length=8.0,
                     k_factor=0.44, flange_depth_a=3.0, flange_depth_b=3.0)
NAMES = {
    core.PATTERN_SLOTS: 'Slots',
    core.PATTERN_SMILE_ARC: 'Smile (arc)',
    core.PATTERN_SMILE_TRAPEZOID: 'Smile (trapezoid)',
    core.PATTERN_OFFSET_SLITS: 'Offset slits',
}
SCALE = 100.0   # px per cm
ROW = 120


def _arc_path(a, m, b, X, Y):
    (cx, cy), r = core.slits._circle_through(a, m, b)
    cross = (m[0] - a[0]) * (b[1] - a[1]) - (m[1] - a[1]) * (b[0] - a[0])
    sweep = 1 if cross < 0 else 0   # SVG y is flipped below, so invert
    return f'A {r * SCALE:.2f} {r * SCALE:.2f} 0 0 {sweep} {X(b[0]):.2f} {Y(b[1]):.2f}'


def main(out):
    parts = []
    width = BEND.length * SCALE + 40
    for row, pattern in enumerate(core.PATTERNS):
        p = core.recommended_params(BEND, pattern=pattern)
        y0 = 40 + row * ROW
        tc = 0.5 * core.bend_allowance(BEND)
        X = lambda s: 20 + s * SCALE
        Y = lambda t, y0=y0: y0 + 50 - (t - tc) * SCALE
        label = NAMES[pattern]
        if pattern in core.SLIT_PATTERNS:
            label += (f'  (strap {core.strap_width(BEND, p) * 10:.2f} mm,'
                      f' {math.degrees(core.strap_angle(p)):.0f} deg)')
        parts.append(f'<text x="20" y="{y0}" font-family="sans-serif" font-size="13">{label}</text>')
        parts.append(f'<line x1="{X(0)}" y1="{Y(tc)}" x2="{X(BEND.length)}" y2="{Y(tc)}" '
                     f'stroke="#bbb" stroke-dasharray="4 3"/>')
        for prims in core.layout_cuts(BEND, p):
            d = []
            for prim in prims:
                if prim[0] == 'circle':
                    _, c, r = prim
                    parts.append(f'<circle cx="{X(c[0]):.2f}" cy="{Y(c[1]):.2f}" r="{r * SCALE:.2f}" fill="#d33"/>')
                    continue
                start = prim[1]
                if not d:
                    d.append(f'M {X(start[0]):.2f} {Y(start[1]):.2f}')
                if prim[0] == 'line':
                    d.append(f'L {X(prim[2][0]):.2f} {Y(prim[2][1]):.2f}')
                else:
                    d.append(_arc_path(prim[1], prim[2], prim[3], X, Y))
            if d:
                parts.append(f'<path d="{" ".join(d)} Z" fill="#d33" stroke="none"/>')
    height = 40 + len(core.PATTERNS) * ROW
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height}" '
           f'viewBox="0 0 {width:.0f} {height}"><rect width="100%" height="100%" fill="white"/>'
           + ''.join(parts) + '</svg>')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(svg)
    print('wrote', out)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'patterns.svg')
