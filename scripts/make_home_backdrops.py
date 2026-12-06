"""Draw the two home-page backdrops as SVG (owner, 2026-12-01): original artwork, on a data
insights theme, one for each portal.

    uv run scripts/make_home_backdrops.py            # write assets/home-backdrop-*.svg
    uv run scripts/make_home_backdrops.py --check    # fail if the files differ from the drawing

- **Tenant portal, "Constellation"**: fine navy lines rising to the right, with linked
  points along them and a few gold ones.
- **Admin portal, "Orbits"**: bronze arcs sweeping out from the bottom right corner, with
  navy and gold points riding them.

The two are related (the same points and fine lines, the portal's own colours) and told
apart at a glance (navy with gold accents; bronze and gold with navy accents).

Abstract on purpose: no text, no axis, no figure that could be read as real data. No
animation, no script, no link and nothing loaded from elsewhere: `tests/unit/
test_home_backdrops.py` holds each of these on the files. Each drawing is 1200 by 460,
sits at the bottom right of its page and fades out to the left, to the top and at its
edges, so it never ends in a hard line and is faint where it is nearest the page's content.

Deterministic: every number comes from a fixed seed, and is written with one decimal.
"""

from __future__ import annotations

import argparse
import itertools
import math
import random
import sys
from collections.abc import Callable
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"
# The portal's own colours (portal/src/theme.ts).
NAVY, GOLD, BRONZE = "#14213D", "#F2B632", "#B07D12"
W, H = 1200, 460

# Out to the left, and a short fade at the right edge.
ACROSS = (
    '<stop offset="0.05" stop-color="#000"/><stop offset="0.45" stop-color="#777"/>'
    '<stop offset="0.9" stop-color="#fff"/><stop offset="1" stop-color="#000"/>'
)
# Out to the top, and a short fade at the bottom edge. The top of a drawing is what is
# nearest the page's content.
DOWN = (
    '<stop offset="0" stop-color="#000"/><stop offset="0.3" stop-color="#fff"/>'
    '<stop offset="0.86" stop-color="#fff"/><stop offset="1" stop-color="#000"/>'
)
# Orbits reaches the top of its box with whole arcs and points, so its top fades over more
# of its height (owner, 2026-12-02): nothing is at full strength in its upper half.
DOWN_SLOWLY = (
    '<stop offset="0.04" stop-color="#000"/><stop offset="0.3" stop-color="#555"/>'
    '<stop offset="0.55" stop-color="#fff"/><stop offset="0.86" stop-color="#fff"/>'
    '<stop offset="1" stop-color="#000"/>'
)


def n(value: float) -> str:
    """A coordinate as short as it can be written."""
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text if text not in ("-0", "") else "0"


def svg(body: list[str], down: str) -> str:
    """The artwork inside two masks that fade it out, one across and one down."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" fill="none">'
        f'<defs><linearGradient id="a">{ACROSS}</linearGradient>'
        f'<linearGradient id="d" x2="0" y2="1">{down}</linearGradient>'
        f'<mask id="m"><rect width="{W}" height="{H}" fill="url(#a)"/></mask>'
        f'<mask id="n"><rect width="{W}" height="{H}" fill="url(#d)"/></mask></defs>'
        f'<g mask="url(#m)"><g mask="url(#n)">{"".join(body)}</g></g></svg>\n'
    )


Point = tuple[float, float]


def cubic(p0: Point, p1: Point, p2: Point, p3: Point, t: float) -> Point:
    u = 1 - t
    x = u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0]
    y = u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]
    return x, y


def nearest(points: list[Point], x: float) -> Point:
    """The point whose x is nearest to `x`."""
    return min(points, key=lambda point: abs(point[0] - x))


def constellation() -> str:
    """The tenant portal: fine rising lines, linked points, a few gold."""
    # A drawing, not a secret: a fixed seed, so the file is the same every time.
    rng = random.Random(11)  # noqa: S311  # nosec B311
    body: list[str] = []
    curves: list[tuple[Point, Point, Point, Point]] = []
    for i in range(5):
        lift = i * 58
        p0 = (40.0, 430 - lift * 0.25)
        p1 = (380.0, 420 - lift * 0.6 + rng.uniform(-20, 20))
        p2 = (760.0, 300 - lift + rng.uniform(-30, 30))
        p3 = (1210.0, 250 - lift * 1.05)
        curves.append((p0, p1, p2, p3))
        body.append(
            f'<path d="M{n(p0[0])} {n(p0[1])}C{n(p1[0])} {n(p1[1])} {n(p2[0])} {n(p2[1])} '
            f'{n(p3[0])} {n(p3[1])}" stroke="{NAVY}" stroke-width="{n(1.1 + i * 0.12)}" '
            f'opacity="{n(0.34 - i * 0.04)}"/>'
        )
    rows: list[list[Point]] = []
    for curve in curves:
        ts = sorted(rng.uniform(0.3, 0.98) for _ in range(6))
        rows.append([cubic(*curve, t) for t in ts])
    links = []
    for upper, lower in itertools.pairwise(rows):
        for a in upper:
            b = nearest(lower, a[0] + 40)
            if abs(b[0] - a[0]) < 150:
                links.append(f"M{n(a[0])} {n(a[1])}L{n(b[0])} {n(b[1])}")
    body.append(f'<path d="{"".join(links)}" stroke="{NAVY}" stroke-width="0.8" opacity="0.2"/>')
    gold = {(0, 4), (1, 5), (2, 3), (3, 5), (4, 4)}
    plain, bright = [], []
    for i, row in enumerate(rows):
        for j, (x, y) in enumerate(row):
            if (i, j) in gold:
                bright.append(
                    f'<circle cx="{n(x)}" cy="{n(y)}" r="9" stroke="{GOLD}" opacity="0.55"/>'
                    f'<circle cx="{n(x)}" cy="{n(y)}" r="4.5" fill="{GOLD}"/>'
                )
            else:
                plain.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(2.4 + (j % 3) * 0.6)}"/>')
    body.append(f'<g fill="{NAVY}" opacity="0.5">{"".join(plain)}</g>')
    body.append("".join(bright))
    return svg(body, DOWN)


def orbits() -> str:
    """The admin portal: concentric arcs from the corner, with points riding them."""
    # A drawing, not a secret: a fixed seed, so the file is the same every time.
    rng = random.Random(23)  # noqa: S311  # nosec B311
    body: list[str] = []
    cx, cy = W + 40, H + 60
    arcs = []
    for i, radius in enumerate(range(150, 900, 75)):
        dash = ' stroke-dasharray="2 9"' if i % 3 == 1 else ""
        arcs.append(
            f'<path d="M{n(cx - radius)} {n(cy)}A{radius} {radius} 0 0 1 {n(cx)} {n(cy - radius)}" '
            f'stroke-width="{n(1.4 - i * 0.06)}"{dash}/>'
        )
    body.append(f'<g stroke="{BRONZE}" opacity="0.5">{"".join(arcs)}</g>')
    rays = []
    for step in range(1, 8):
        angle = math.pi + step * (math.pi / 2) / 8
        rays.append(
            f"M{n(cx + math.cos(angle) * 150)} {n(cy + math.sin(angle) * 150)}"
            f"L{n(cx + math.cos(angle) * 830)} {n(cy + math.sin(angle) * 830)}"
        )
    body.append(f'<path d="{"".join(rays)}" stroke="{BRONZE}" stroke-width="0.7" opacity="0.28"/>')
    for i, radius in enumerate(range(150, 900, 75)):
        for _ in range(2 + i % 2):
            angle = math.pi + rng.uniform(0.12, 0.9) * (math.pi / 2)
            x, y = cx + math.cos(angle) * radius, cy + math.sin(angle) * radius
            if not (0 < x < W and 0 < y < H):
                continue
            if rng.random() < 0.3:
                body.append(
                    f'<circle cx="{n(x)}" cy="{n(y)}" r="10" stroke="{NAVY}" opacity="0.35"/>'
                    f'<circle cx="{n(x)}" cy="{n(y)}" r="5" fill="{NAVY}" opacity="0.85"/>'
                )
            else:
                body.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="4" fill="{GOLD}"/>')
    return svg(body, DOWN_SLOWLY)


DRAWINGS: dict[str, Callable[[], str]] = {
    "home-backdrop-tenant.svg": constellation,
    "home-backdrop-admin.svg": orbits,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--check", action="store_true", help="write nothing; fail on a difference")
    args = parser.parse_args()
    differing = 0
    for name, draw in DRAWINGS.items():
        text, path = draw(), ASSETS / name
        size = len(text.encode())
        if args.check:
            same = path.is_file() and path.read_text(encoding="utf-8") == text
            differing += not same
            print(f"{'ok' if same else 'DIFFERS'}: {name} ({size} bytes)")
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
            print(f"wrote {name} ({size} bytes)")
    return 1 if differing else 0


if __name__ == "__main__":
    sys.exit(main())
