"""Guilloche rosettes: the fine linework that passports and banknotes use as proof.

A rosette is one closed curve repeated at equal angles, once per resource, so the
density of the figure is the number of entries behind it. The curve depends only on
the seed, which keeps each page's figure stable from one build to the next.
"""
from __future__ import annotations

import hashlib
from math import cos, pi, sin

STEPS = 72


def _curve(seed: str) -> str:
    a, b, c, d = hashlib.sha256(seed.encode()).digest()[:4]
    lobes = 3 + a % 4
    depth = 0.10 + b / 255 * 0.12
    breadth = 0.52 + c / 255 * 0.26
    twist = d / 255 * pi
    points = []
    for i in range(STEPS):
        t = 2 * pi * i / STEPS
        r = 1 + depth * cos(lobes * t + twist)
        points.append((44 + 46 * r * cos(t), 46 * breadth * r * sin(t)))
    # The far end sits on the rim whatever the lobes do, so all figures share a size.
    reach = max((x * x + y * y) ** .5 for x, y in points)
    points = [(x * 98 / reach, y * 98 / reach) for x, y in points]

    def mid(p, q):
        return f"{(p[0] + q[0]) / 2:.1f} {(p[1] + q[1]) / 2:.1f}"

    path = [f"M{mid(points[-1], points[0])}"]
    for i, p in enumerate(points):
        path.append(f"Q{p[0]:.1f} {p[1]:.1f} {mid(p, points[(i + 1) % STEPS])}")
    return "".join(path) + "Z"


def rosette(seed: str, count: int, hues: list[int] | None = None) -> str:
    """One line per resource. `hues` colours the lines one by one."""
    ident = "g-" + seed.strip("/").replace("/", "-")
    lines = "".join(
        f'<use href="#{ident}" style="--i:{i}' + (f";--hue:{hues[i]}" if hues else "") + '"/>'
        for i in range(count)
    )
    density = "sparse" if count < 16 else "dense" if count > 100 else "even"
    return (
        f'<svg class="rosette {density}" viewBox="-100 -100 200 200" style="--n:{count}" aria-hidden="true">'
        f'<defs><path id="{ident}" d="{_curve(seed)}"/></defs>{lines}</svg>'
    )
