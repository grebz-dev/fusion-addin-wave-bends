"""Draw the add-in's icons and render the PNG sizes Fusion uses.

Writes:
  wavebends/AddInIcon.svg                       add-in icon (Scripts and Add-Ins)
  docs/icon.svg                                 the same icon, for the README
  wavebends/commands/<cmd>/resources/*.png      16, 32, 64 px and @2x
for Wave Bend, Wave Bend Flange, Edit Wave Bend and Re-solve Wave Bends.

The icon is a sheet bent 90 degrees, seen isometrically, with three slots
running across the bend. Flange adds a plus, Edit a pencil, Re-solve a
circular arrow.

Needs Inkscape on PATH (or at the default install path).

    python tools/make_icons.py
"""

import math
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Palette: flat steel blues, dark slots, orange accent for overlays.
WALL = '#7f9bb8'
FLOOR = '#b4c8dc'
EDGE = '#2f4a66'
SLOT = '#1b2836'
ACCENT = '#f08a24'

# Isometric axes in a 64 x 64 box: the bend line runs along A (right, away),
# the floor flange comes toward the viewer along B, the wall goes up.
A = (math.cos(math.radians(30)), -0.5)
B = (math.cos(math.radians(30)), 0.5)


def _add(p, v, k=1.0):
    return (p[0] + v[0] * k, p[1] + v[1] * k)


def _pts(points):
    return ' '.join(f'{x:.2f},{y:.2f}' for x, y in points)


def _base(scale_overlay: bool) -> str:
    """The bent sheet. scale_overlay leaves room bottom-right for a badge."""
    bend_len = 28.0 if not scale_overlay else 24.0
    floor_len = 28.0 if not scale_overlay else 22.0
    wall_h = 28.0 if not scale_overlay else 24.0
    s = (6.0, 46.0) if not scale_overlay else (5.0, 41.0)
    e = _add(s, A, bend_len)
    s_floor, e_floor = _add(s, B, floor_len), _add(e, B, floor_len)
    s_top, e_top = (s[0], s[1] - wall_h), (e[0], e[1] - wall_h)

    out = []
    out.append(f'<polygon points="{_pts([s, e, e_top, s_top])}" fill="{WALL}" '
               f'stroke="{EDGE}" stroke-width="2" stroke-linejoin="round"/>')
    out.append(f'<polygon points="{_pts([s, e, e_floor, s_floor])}" fill="{FLOOR}" '
               f'stroke="{EDGE}" stroke-width="2" stroke-linejoin="round"/>')
    # Slots: each runs up the wall, round the bend and onto the floor.
    for t in (0.22, 0.5, 0.78):
        p = _add(s, A, bend_len * t)
        up = (p[0], p[1] - 7.5)
        down = _add(p, B, 8.0)
        out.append(f'<polyline points="{_pts([up, p, down])}" fill="none" stroke="{SLOT}" '
                   f'stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>')
    return '\n  '.join(out)


def _pencil() -> str:
    # A pencil from bottom-right toward the middle, in a white-ringed badge.
    return f'''<g transform="translate(47 47) rotate(45)">
    <rect x="-4.5" y="-15" width="9" height="22" rx="1.5" fill="{ACCENT}" stroke="#ffffff" stroke-width="2.4"/>
    <rect x="-4.5" y="-15" width="9" height="22" rx="1.5" fill="{ACCENT}" stroke="{EDGE}" stroke-width="1.2"/>
    <polygon points="-4.5,7 4.5,7 0,15" fill="#f4d9b0" stroke="{EDGE}" stroke-width="1.2" stroke-linejoin="round"/>
    <polygon points="-1.6,12 1.6,12 0,15" fill="{EDGE}"/>
    <line x1="-4.5" y1="-10" x2="4.5" y2="-10" stroke="{EDGE}" stroke-width="1.2"/>
  </g>'''


def _plus() -> str:
    # A plus badge, bottom-right: Create.
    cx, cy, a = 47.0, 47.0, 8.5
    bars = (f'M {cx - a} {cy} L {cx + a} {cy} M {cx} {cy - a} L {cx} {cy + a}')
    return f'''<path d="{bars}" stroke="#ffffff" stroke-width="9" stroke-linecap="round"/>
  <path d="{bars}" stroke="{ACCENT}" stroke-width="4.6" stroke-linecap="round"/>'''


def _refresh() -> str:
    # Circular arrow badge, bottom-right.
    cx, cy, r = 47.0, 47.0, 10.0
    a0, a1 = math.radians(-60), math.radians(220)
    p0 = (cx + r * math.cos(a0), cy + r * math.sin(a0))
    p1 = (cx + r * math.cos(a1), cy + r * math.sin(a1))
    # Arrowhead at p0, pointing along the direction of travel (decreasing angle).
    tang = (math.sin(a0), -math.cos(a0))
    norm = (math.cos(a0), math.sin(a0))
    tip = _add(p0, tang, 6.0)
    h1 = _add(p0, norm, 5.0)
    h2 = _add(p0, norm, -5.0)
    # From 220 degrees down to -60: 280 degrees with decreasing angle.
    arc = (f'M {p1[0]:.2f} {p1[1]:.2f} A {r} {r} 0 1 0 {p0[0]:.2f} {p0[1]:.2f}')
    head = _pts([tip, h1, h2])
    # A white halo under the arrow keeps it readable over the sheet.
    return f'''<path d="{arc}" fill="none" stroke="#ffffff" stroke-width="7.5" stroke-linecap="round"/>
  <polygon points="{head}" fill="#ffffff" stroke="#ffffff" stroke-width="3.5" stroke-linejoin="round"/>
  <path d="{arc}" fill="none" stroke="{ACCENT}" stroke-width="4.2" stroke-linecap="round"/>
  <polygon points="{head}" fill="{ACCENT}" stroke="{ACCENT}" stroke-width="1" stroke-linejoin="round"/>'''


def svg(kind: str) -> str:
    badge = {'base': '', 'flange': _plus(), 'edit': _pencil(), 'resolve': _refresh()}[kind]
    body = _base(scale_overlay=kind != 'base')
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
  <title>Wave Bends</title>
  {body}
  {badge}
</svg>
'''


def _inkscape() -> str:
    exe = shutil.which('inkscape') or r'C:\Program Files\Inkscape\bin\inkscape.exe'
    if not os.path.exists(exe) and not shutil.which(exe):
        sys.exit('Inkscape not found')
    return exe


def render(svg_text: str, out_dir: str):
    os.makedirs(out_dir, exist_ok=True)
    exe = _inkscape()
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, 'icon.svg')
        with open(src, 'w', encoding='utf-8') as f:
            f.write(svg_text)
        for name, px in (('16x16', 16), ('16x16@2x', 32), ('32x32', 32),
                         ('32x32@2x', 64), ('64x64', 64), ('64x64@2x', 128)):
            subprocess.run([exe, src, '--export-type=png',
                            f'--export-filename={os.path.join(out_dir, name + ".png")}',
                            f'--export-width={px}', f'--export-height={px}'],
                           check=True, capture_output=True)


def main():
    base = svg('base')
    for path in (os.path.join(ROOT, 'wavebends', 'AddInIcon.svg'),
                 os.path.join(ROOT, 'docs', 'icon.svg')):
        with open(path, 'w', encoding='utf-8') as f:
            f.write(base)
    cmds = os.path.join(ROOT, 'wavebends', 'commands')
    render(base, os.path.join(cmds, 'waveBend', 'resources'))
    render(svg('flange'), os.path.join(cmds, 'waveFlange', 'resources'))
    render(svg('edit'), os.path.join(cmds, 'editWave', 'resources'))
    render(svg('resolve'), os.path.join(cmds, 'resolveWaves', 'resources'))
    print('icons written')


if __name__ == '__main__':
    main()
