"""Canvas node-visibility gate for the share-image capture recipe.

Pure stdlib so tests can exercise it in the standard test environment
without Pillow. The capture script crops the screenshot to the graph
canvas's DOM rect, feeds this module the color counts, and refuses to
composite unless real node pixels are present.

History (I1): the original gate counted bright pixels over a fixed band
that included toolbar, sidebar, and HUD chrome, so it passed even when the
sigma canvas was empty — which is exactly what shipped in the placeholder
og-image. Sampling the canvas rect alone removes that false confidence.
"""

from __future__ import annotations

from collections.abc import Sequence
from collections import Counter

# A pixel is "node-like" when its brightest channel clears this value; the
# blank sigma stage paints #5b5b5b (max 91), UI chrome lives in its own
# bands, and rendered nodes/labels are far brighter.
BRIGHT_THRESHOLD = 110

# Rendered nodes, labels, and edges on a real graph produce tens of
# thousands of bright device pixels at capture scale; an empty canvas
# produces none. The margin makes the gate robust without weakening it.
MIN_BRIGHT_PIXELS = 3000


def gate_region(
    canvas: tuple[int, int, int, int],
    viewport: tuple[int, int, int, int],
    hud: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int]:
    """Sample region = canvas rect ∩ viewport, minus the HUD overlay strip.

    The HUD floats over the canvas's left edge, so excluding it leaves the
    open canvas area where rendered nodes appear. Returns (x, y, w, h);
    the caller must fail fast when the region collapses to nothing.
    """
    cx, cy, cw, ch = canvas
    vx, vy, vw, vh = viewport
    x0 = max(cx, vx)
    y0 = max(cy, vy)
    x1 = min(cx + cw, vx + vw)
    y1 = min(cy + ch, vy + vh)
    if hud is not None:
        hx, hy, hw, hh = hud
        hud_right = hx + hw
        if y0 < hy + hh and y1 > hy and x0 < hud_right:
            x0 = max(x0, hud_right)
    return (x0, y0, max(x1 - x0, 0), max(y1 - y0, 0))


def crop_histogram(
    pixels: Sequence[tuple[int, int, int]],
    width: int,
    height: int,
    rect: tuple[int, int, int, int],
) -> list[tuple[int, tuple[int, int, int]]]:
    """Count colors inside rect (x, y, w, h) of a row-major RGB pixel frame.

    Everything outside the rect — toolbar, sidebar, HUD chrome — is
    excluded from the counts by construction.
    """
    x0, y0, w, h = rect
    x1 = min(x0 + w, width)
    y1 = min(y0 + h, height)
    counts: Counter = Counter()
    for y in range(max(y0, 0), y1):
        row = y * width
        for x in range(max(x0, 0), x1):
            counts[pixels[row + x]] += 1
    return [(count, color) for color, count in counts.items()]


def bright_pixel_count(counts: list[tuple[int, tuple[int, int, int]]]) -> int:
    """Sum the counts of pixels whose max channel exceeds BRIGHT_THRESHOLD."""
    return sum(
        count
        for count, color in counts
        if max(color[0], color[1], color[2]) > BRIGHT_THRESHOLD
    )


def canvas_gate_accepts(
    counts: list[tuple[int, tuple[int, int, int]]],
    min_bright: int = MIN_BRIGHT_PIXELS,
) -> bool:
    """True only when the canvas region shows node-like render output.

    min_bright is calibrated for the production capture resolution
    (device-scale 2); synthetic-image tests pass a value scaled to their
    own frame size.
    """
    return bright_pixel_count(counts) >= min_bright
