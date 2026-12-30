#!/usr/bin/env python3
"""Pull the camera and render drawings out of the approved mockups' HTML, so the render harness shows the same pictures
the mockups were drawn with. Usage: home-fixture-pictures.py <design src dir> <out dir>. Reads files; sends nothing."""
import re
import sys
from pathlib import Path

src, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)


def grab(name: str, cls: str) -> list[str]:
    s = (src / name).read_text()
    return [m.group(1) for m in re.finditer(r'<div class="pic %s"[^>]*>(<svg.*?</svg>)' % cls, s, flags=re.S)]


def save(name: str, svg: str) -> None:
    if 'xmlns' not in svg:
        svg = svg.replace('<svg', '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    svg = re.sub(r'style="[^"]*"', '', svg, count=1)
    (out / name).write_text(svg)


for i, c in enumerate(grab('mac-01-printers-home.html', 'cam')):
    save(f'cam{i}.svg', c)
for i, c in enumerate(grab('mac-01-printers-home.html', 'render')):
    save(f'render{i}.svg', c)
for i, c in enumerate(grab('mac-05-failure-alert.html', 'cam')):
    save(f'alert{i}.svg', c)
