"""Branding asset contract tests.

Verifies the generated favicon/app-icon assets exist with the exact
dimensions the branding plan pins. The standard test environment has no
Pillow, so these checks parse binary headers directly: PNG IHDR via
struct, ICO ICONDIR per the ICO specification.
"""

from __future__ import annotations

import re
import struct
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ICO_EXPECTED_SIZES = {(16, 16), (32, 32), (48, 48)}

PNG_DIMENSIONS: dict[str, tuple[int, int]] = {
    "visualizer/public/favicon-96x96.png": (96, 96),
    "visualizer/public/apple-touch-icon.png": (180, 180),
    "visualizer/public/icons/icon-192.png": (192, 192),
    "visualizer/public/icons/icon-512.png": (512, 512),
    "visualizer/public/icons/icon-maskable-512.png": (512, 512),
    "docs/favicon-96x96.png": (96, 96),
    "docs/apple-touch-icon.png": (180, 180),
}

SVG_ASSETS = [
    "assets/branding/parsidion.svg",
    "visualizer/public/favicon.svg",
    "docs/favicon.svg",
]

ICO_ASSETS = [
    "visualizer/app/favicon.ico",
    "docs/favicon.ico",
]


def _png_dimensions(path: Path) -> tuple[int, int]:
    """Return (width, height) from the PNG IHDR header."""
    data = path.read_bytes()
    assert data[:8] == PNG_SIGNATURE, f"{path.name}: missing PNG signature"
    length, chunk_type = struct.unpack(">I4s", data[8:16])
    assert chunk_type == b"IHDR", f"{path.name}: first chunk is not IHDR"
    assert length == 13, f"{path.name}: unexpected IHDR length {length}"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _ico_sizes(path: Path) -> set[tuple[int, int]]:
    """Return the set of (width, height) images declared in an ICO ICONDIR.

    Per the ICO spec each directory entry stores width/height in one byte
    where 0 means 256.
    """
    data = path.read_bytes()
    reserved, icon_type, count = struct.unpack("<HHH", data[:6])
    assert reserved == 0, f"{path.name}: ICONDIR reserved field is nonzero"
    assert icon_type == 1, f"{path.name}: ICONDIR type is not 1 (icon)"
    sizes: set[tuple[int, int]] = set()
    for index in range(count):
        entry = data[6 + index * 16 : 22 + index * 16]
        width, height = entry[0], entry[1]
        sizes.add((256 if width == 0 else width, 256 if height == 0 else height))
    return sizes


@pytest.mark.parametrize("relative", sorted(PNG_DIMENSIONS))
def test_png_asset_dimensions(relative: str) -> None:
    path = REPO_ROOT / relative
    assert path.is_file(), f"missing generated asset: {relative}"
    assert _png_dimensions(path) == PNG_DIMENSIONS[relative], relative


@pytest.mark.parametrize("relative", sorted(SVG_ASSETS))
def test_svg_asset_exists(relative: str) -> None:
    assert (REPO_ROOT / relative).is_file(), f"missing generated asset: {relative}"


@pytest.mark.parametrize("relative", sorted(ICO_ASSETS))
def test_ico_directory_entries(relative: str) -> None:
    path = REPO_ROOT / relative
    assert path.is_file(), f"missing generated asset: {relative}"
    assert _ico_sizes(path) == ICO_EXPECTED_SIZES, relative


FORBIDDEN_ASSETS = [
    # Next's app router serves visualizer/app/favicon.ico at /favicon.ico; a
    # copy in public/ would collide with that route.
    "visualizer/public/favicon.ico",
]


def test_forbidden_assets_absent() -> None:
    for relative in FORBIDDEN_ASSETS:
        assert not (REPO_ROOT / relative).exists(), (
            f"forbidden duplicate asset: {relative}"
        )


OG_IMAGE_RELATIVE = "https://paulrobello.github.io/parsidion/og-image.png"

SLIDESHOW_DECKS = [
    "project-explorer",
    "research-agent",
    "vault-architecture",
    "vault-deduplicator",
    "vault-explorer",
]

SLIDESHOW_ICON_LINKS = [
    "favicon.svg",
    "favicon-96x96.png",
    "apple-touch-icon.png",
]


def _head(html: str) -> str:
    """Return the <head>...</head> block of an HTML document."""
    start = html.index("<head>")
    end = html.index("</head>", start)
    return html[start:end]


def _meta_contents(head: str, attr: str, value: str) -> list[str]:
    """Return every content value of <meta {attr}="{value}"> in a head block."""
    pattern = re.compile(
        rf'<meta\s+[^>]*?{attr}="{re.escape(value)}"[^>]*?content="([^"]*)"',
        re.IGNORECASE,
    )
    return pattern.findall(head)


@pytest.mark.parametrize(
    "relative", ["visualizer/public/og-image.png", "docs/og-image.png"]
)
def test_og_image_dimensions_and_size(relative: str) -> None:
    path = REPO_ROOT / relative
    assert path.is_file(), f"missing share image: {relative}"
    assert _png_dimensions(path) == (1200, 630), relative
    size = path.stat().st_size
    assert size < 600_000, f"{relative} is {size} bytes, limit is 600_000"


@pytest.mark.parametrize("stem", SLIDESHOW_DECKS)
def test_slideshow_head_metadata(stem: str) -> None:
    relative = f"docs/{stem}-slideshow.html"
    path = REPO_ROOT / relative
    assert path.is_file(), f"missing slideshow: {relative}"
    head = _head(path.read_text(encoding="utf-8"))

    canonical = f"https://paulrobello.github.io/parsidion/{stem}-slideshow.html"
    assert _meta_contents(head, "property", "og:url") == [canonical], relative
    assert (
        f'<link rel="canonical" href="{canonical}">'
    ) in head or f'<link rel="canonical" href="{canonical}"' in head, relative

    # og / twitter both point at the shared absolute docs card image.
    assert _meta_contents(head, "property", "og:image") == [OG_IMAGE_RELATIVE], relative
    assert _meta_contents(head, "name", "twitter:image") == [OG_IMAGE_RELATIVE], (
        relative
    )
    assert _meta_contents(head, "property", "og:image:width") == ["1200"], relative
    assert _meta_contents(head, "property", "og:image:height") == ["630"], relative
    assert _meta_contents(head, "name", "twitter:image:width") == ["1200"], relative
    assert _meta_contents(head, "name", "twitter:image:height") == ["630"], relative
    assert _meta_contents(head, "name", "twitter:card") == ["summary_large_image"], (
        relative
    )
    assert _meta_contents(head, "property", "og:type") == ["article"], relative
    assert _meta_contents(head, "property", "og:site_name") == ["Parsidion"], relative

    # og:title must exist and match the deck's actual <title> text.
    title_match = re.search(r"<title>([^<]+)</title>", head)
    assert title_match, f"{relative}: missing <title>"
    og_title = _meta_contents(head, "property", "og:title")
    assert og_title == [title_match.group(1)], relative

    # Relative icon links must resolve to files that exist in docs/.
    docs_dir = REPO_ROOT / "docs"
    for icon in SLIDESHOW_ICON_LINKS:
        href_match = re.search(
            rf'<link\s+rel="(?:icon|apple-touch-icon)"[^>]*?href="{re.escape(icon)}"',
            head,
        )
        assert href_match, f"{relative}: missing icon link for {icon}"
        assert (docs_dir / icon).is_file(), f"{relative}: icon target missing: {icon}"


def test_share_cards_and_slideshow_metadata() -> None:
    """Aggregate contract: share images exist within budget and every deck
    head carries canonical, Open Graph, Twitter, and local icon wiring."""
    for relative in ("visualizer/public/og-image.png", "docs/og-image.png"):
        path = REPO_ROOT / relative
        assert path.is_file(), f"missing share image: {relative}"
        assert _png_dimensions(path) == (1200, 630), relative
        assert path.stat().st_size < 600_000, relative
    for stem in SLIDESHOW_DECKS:
        test_slideshow_head_metadata(stem)


def test_icon_assets() -> None:
    """Aggregate contract: every branding asset is present with pinned dimensions."""
    for relative, dimensions in PNG_DIMENSIONS.items():
        path = REPO_ROOT / relative
        assert path.is_file(), f"missing generated asset: {relative}"
        assert _png_dimensions(path) == dimensions, relative
    for relative in SVG_ASSETS:
        assert (REPO_ROOT / relative).is_file(), f"missing generated asset: {relative}"
    for relative in ICO_ASSETS:
        path = REPO_ROOT / relative
        assert path.is_file(), f"missing generated asset: {relative}"
        assert _ico_sizes(path) == ICO_EXPECTED_SIZES, relative


class TestCanvasNodeVisibilityGate:
    """I1 fix: the capture gate must sample ONLY the graph-canvas region.

    The old gate counted bright pixels over a fixed band that included
    toolbar, sidebar, and HUD chrome, so it passed even when the graph
    canvas was empty (the committed og-image placeholder proves it). Pure
    stdlib: synthetic frames are flat RGB pixel arrays, so these tests run
    in the standard test environment without Pillow.
    """

    WIDTH, HEIGHT = 60, 40
    DARK = (10, 10, 12)
    GRAY_BLANK = (91, 91, 91)  # the blank sigma v4 stage color, #5b5b5b
    TEAL_NODE = (0, 255, 200)

    def blank_frame(self, color=DARK):
        return [color] * (self.WIDTH * self.HEIGHT)

    def frame_with(self, rect, color):
        pixels = self.blank_frame()
        x0, y0, w, h = rect
        for y in range(y0, min(y0 + h, self.HEIGHT)):
            for x in range(x0, min(x0 + w, self.WIDTH)):
                pixels[y * self.WIDTH + x] = color
        return pixels

    def test_dark_canvas_rejected(self):
        from share_image_gate import canvas_gate_accepts, crop_histogram

        rect = (20, 10, 30, 20)
        hist = crop_histogram(
            self.blank_frame(self.DARK), self.WIDTH, self.HEIGHT, rect
        )
        assert not canvas_gate_accepts(hist)

    def test_blank_gray_canvas_rejected(self):
        # The exact field failure: sigma v4 paints #5b5b5b (91,91,91), max
        # channel 91 <= BRIGHT_THRESHOLD. The old chrome-sampling gate passed
        # this; the canvas-only gate must reject it.
        from share_image_gate import (
            BRIGHT_THRESHOLD,
            canvas_gate_accepts,
            crop_histogram,
        )

        assert BRIGHT_THRESHOLD > max(self.GRAY_BLANK)
        rect = (20, 10, 30, 20)
        hist = crop_histogram(
            self.blank_frame(self.GRAY_BLANK), self.WIDTH, self.HEIGHT, rect
        )
        assert not canvas_gate_accepts(hist)

    def test_bright_pixels_outside_canvas_rect_do_not_count(self):
        # Control: toolbar-band chrome (top strip) is bright but the canvas
        # region is empty — the crop must exclude it, so the gate rejects.
        from share_image_gate import canvas_gate_accepts, crop_histogram

        pixels = self.frame_with((0, 0, self.WIDTH, 5), self.TEAL_NODE)
        rect = (20, 10, 30, 20)
        hist = crop_histogram(pixels, self.WIDTH, self.HEIGHT, rect)
        assert not canvas_gate_accepts(hist)

    def test_bright_node_pixels_inside_canvas_accepted(self):
        from share_image_gate import canvas_gate_accepts, crop_histogram

        rect = (20, 10, 30, 20)
        pixels = self.frame_with((25, 15, 20, 10), self.TEAL_NODE)
        hist = crop_histogram(pixels, self.WIDTH, self.HEIGHT, rect)
        # min_bright scaled to the tiny synthetic frame (production default
        # MIN_BRIGHT_PIXELS is calibrated for the 2x device-scale capture).
        assert canvas_gate_accepts(hist, min_bright=100)


class TestGateRegion:
    """The sample region is canvas ∩ viewport minus the HUD overlay strip."""

    def test_viewport_clamp_truncates_inflated_dom_rect(self):
        # Field case: the DOM reported the canvas 1181 CSS px tall against a
        # 630 px viewport; the un-clamped rect swallowed the HUD band and the
        # gate passed a blank capture.
        from share_image_gate import gate_region

        region = gate_region((240, 42, 960, 1181), viewport=(0, 0, 1200, 630))
        assert region == (240, 42, 960, 588)

    def test_hud_strip_excluded(self):
        from share_image_gate import gate_region

        # HUD floating over the canvas's left edge (field geometry).
        region = gate_region(
            (240, 42, 960, 588),
            viewport=(0, 0, 1200, 630),
            hud=(253, 268, 530, 570),
        )
        assert region[0] == 253 + 530
        assert region[2] == 1200 - (253 + 530)

    def test_region_collapses_when_hud_covers_canvas(self):
        from share_image_gate import gate_region

        region = gate_region(
            (240, 42, 960, 588),
            viewport=(0, 0, 1200, 630),
            hud=(240, 42, 960, 588),
        )
        assert region[2] == 0 and region[3] >= 0
