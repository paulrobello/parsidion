#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = ["pillow==13.0.0"]
# ///
"""Regenerate icons with uv run --script scripts/gen-icons.py.

Requires rsvg-convert on PATH (provided by librsvg). Pass --check to compare
against a fresh render without changing any repository files. Byte parity
assumes the same librsvg, Cairo, and compression library versions.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path

from PIL import Image  # pyright: ignore[reportMissingImports]

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "assets/branding/parsidion.svg"
SVG_NS = "http://www.w3.org/2000/svg"
ICO_SIZES = [(16, 16), (32, 32), (48, 48)]


def full_bleed(master: bytes, *, maskable: bool = False) -> bytes:
    """Replace the tile with full-bleed navy, retaining the master glyph."""
    svg = ET.fromstring(master)
    glyph = svg.find(f"{{{SVG_NS}}}g[@id='glyph']")
    tile = svg.find(f"{{{SVG_NS}}}g[@id='tile']/{{{SVG_NS}}}rect")
    if glyph is None or tile is None:
        raise ValueError("Master SVG must contain the tile and glyph groups")
    svg[:] = [
        ET.Element(
            f"{{{SVG_NS}}}rect", width="512", height="512", fill=tile.attrib["fill"]
        ),
        glyph,
    ]
    if maskable:
        # Keep every part of the glyph within the centered 204.8px safe radius.
        glyph.set("transform", "translate(256 256) scale(1.15) translate(-256 -256)")
    return ET.tostring(svg, default_namespace=None)


def rasterize(renderer: str, svg: bytes, size: int) -> bytes:
    """Render in memory so check mode never writes to the repository."""
    return subprocess.run(
        [renderer, "--width", str(size), "--height", str(size)],
        input=svg,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


def render_assets(renderer: str) -> dict[Path, bytes]:
    master = MASTER.read_bytes()
    favicon_png = rasterize(renderer, master, 96)
    apple = rasterize(renderer, full_bleed(master), 180)
    frames = [
        Image.open(BytesIO(rasterize(renderer, master, size))).convert("RGBA")
        for size, _ in ICO_SIZES
    ]
    ico = BytesIO()
    frames[-1].save(ico, format="ICO", sizes=ICO_SIZES, append_images=frames[:-1])
    return {
        Path("visualizer/app/favicon.ico"): ico.getvalue(),
        Path("visualizer/public/favicon.svg"): master,
        Path("visualizer/public/favicon-96x96.png"): favicon_png,
        Path("visualizer/public/apple-touch-icon.png"): apple,
        Path("visualizer/public/icons/icon-192.png"): rasterize(renderer, master, 192),
        Path("visualizer/public/icons/icon-512.png"): rasterize(renderer, master, 512),
        Path("visualizer/public/icons/icon-maskable-512.png"): rasterize(
            renderer, full_bleed(master, maskable=True), 512
        ),
        Path("docs/favicon.ico"): ico.getvalue(),
        Path("docs/favicon.svg"): master,
        Path("docs/favicon-96x96.png"): favicon_png,
        Path("docs/apple-touch-icon.png"): apple,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="check for missing or stale assets"
    )
    args = parser.parse_args()
    renderer = shutil.which("rsvg-convert")
    if renderer is None:
        parser.error("rsvg-convert is required on PATH (install librsvg)")

    assets = render_assets(renderer)
    drift = False
    for relative, payload in assets.items():
        path = ROOT / relative
        if args.check:
            if not path.is_file() or path.read_bytes() != payload:
                print(f"Missing or stale: {relative}")
                drift = True
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
    if args.check and not drift:
        print(f"OK: {len(assets)} branding assets match a fresh render byte-for-byte.")
    return int(drift)


if __name__ == "__main__":
    raise SystemExit(main())
