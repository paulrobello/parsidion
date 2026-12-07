#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = ["pillow==13.0.0"]
# ///
"""Regenerate the two 1200x630 share cards: uv run --script scripts/render-share-images.py

The visualizer card composites a headless-browser screenshot of the production
visualizer serving a synthetic fixture vault; the docs card is drawn directly.
The fixture vault lives in a temp directory for the lifetime of the run and is
never a personal vault: before capturing, the script verifies the served graph
contains exactly the fixture notes and none of the real vault's note titles.

Deterministic output: fixed fixture content, fixed palette, fixed layout — no
timestamps or randomness in the artwork. The script asserts its own output
constraints (1200x630, < 600_000 bytes) and exits nonzero on violation.

Local server launches are bounded: the visualizer server is killed in a
finally block, and the agentchrome browser session is disconnected.
"""

from __future__ import annotations

from typing import Any, cast

import argparse
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont  # pyright: ignore[reportMissingImports]

import share_image_gate

ROOT = Path(__file__).resolve().parents[1]
VISUALIZER = ROOT / "visualizer"

WIDTH, HEIGHT = 1200, 630
MAX_BYTES = 600_000

NAVY = (13, 16, 32)  # #0d1020
TEAL = (0, 255, 200)  # #00FFC8
GOLD = (255, 215, 0)  # #FFD700
WHITE = (230, 230, 230)
MUTED = (148, 160, 184)

VIZ_PORT = 3999
BUILD_TIMEOUT = 300
SERVER_TIMEOUT = 60
CAPTURE_TIMEOUT = 120

# Fixture note stems must stay obviously synthetic so a leak into a shared
# screenshot is self-evident; they double as GraphData node ids.
FIXTURE_NOTES = [
    {
        "id": "synthetic-quantum-orchards",
        "title": "Synthetic Quantum Orchards",
        "type": "pattern",
        "tags": ["fixture", "orchards"],
    },
    {
        "id": "synthetic-neon-lagoons",
        "title": "Synthetic Neon Lagoons",
        "type": "debugging",
        "tags": ["fixture", "lagoons"],
    },
    {
        "id": "synthetic-teal-canyons",
        "title": "Synthetic Teal Canyons",
        "type": "research",
        "tags": ["fixture", "canyons"],
    },
    {
        "id": "synthetic-gold-orchard",
        "title": "Synthetic Gold Orchard",
        "type": "tool",
        "tags": ["fixture", "orchard"],
    },
    {
        "id": "synthetic-quiet-forest",
        "title": "Synthetic Quiet Forest",
        "type": "knowledge",
        "tags": ["fixture", "forest"],
    },
    {
        "id": "synthetic-paper-rivers",
        "title": "Synthetic Paper Rivers",
        "type": "pattern",
        "tags": ["fixture", "rivers"],
    },
]


def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(cmd, check=True, **kwargs)  # pyright: ignore[reportCallIssue]


# --- fixture vault -------------------------------------------------------


def write_fixture(vault: Path) -> None:
    """Handcraft a tiny vault: frontmatter notes + a GraphData graph.json."""
    (vault / "Patterns").mkdir(parents=True)
    now = 1_700_000_000_000
    nodes: list[dict] = []
    for index, note in enumerate(FIXTURE_NOTES):
        related = FIXTURE_NOTES[(index + 1) % len(FIXTURE_NOTES)]["id"]
        body = (
            "---\n"
            f'title: "{note["title"]}"\n'
            f"date: 2026-01-0{index + 1}\n"
            f"type: {note['type']}\n"
            f"tags: [{', '.join(note['tags'])}]\n"
            "confidence: high\n"
            f'related: ["[[{related}]]"]\n'
            "---\n\n"
            f"# {note['title']}\n\n"
            "Placeholder body for the share-image fixture vault.\n"
        )
        (vault / "Patterns" / f"{note['id']}.md").write_text(body)
        nodes.append(
            {
                "id": note["id"],
                "title": note["title"],
                "type": note["type"],
                "folder": "Patterns",
                "path": f"Patterns/{note['id']}.md",
                "tags": note["tags"],
                # Sized so getNodeSize(incoming_links) spans ~3-8px radii:
                # visible node discs with labels on the larger hubs (the
                # labelRenderedSizeThreshold is 6), which is also what gives
                # the canvas-visibility gate its bright pixels.
                "incoming_links": [50, 35, 20, 12, 8, 4][index],
                "mtime": now + index,
                "status": "live",
            }
        )
    edges = [
        {
            "s": a["id"],
            "t": b["id"],
            # Above the visualizer's default 0.80 similarity filter so every
            # edge survives rendering on the default Semantic edge source.
            "w": 0.9 + 0.01 * i,
            "kind": "semantic" if i % 4 else "wiki",
        }
        for i, (a, b) in enumerate(zip(nodes, nodes[1:], strict=False))
    ]
    graph = {
        "meta": {
            "generated": "2026-01-06T00:00:00",
            "note_count": len(nodes),
            "edge_count": len(edges),
            "min_semantic_threshold": 0.5,
            "schema_version": 2,
            "include_daily": False,
            "max_neighbors": 15,
        },
        "nodes": nodes,
        "edges": edges,
    }
    (vault / "graph.json").write_text(json.dumps(graph, indent=2))


def resolve_real_vault() -> Path | None:
    """Resolve the real vault via vault_resolve.py (ENH-009), the single resolver.

    Delegation uses the server contract, which (deliberately) lacks the
    client-only CLAUDE_VAULT and cwd/.claude/vault channels; None means no
    real vault is resolvable, which degenerates the privacy cross-check
    exactly like the previous missing-~/ParsidionVault case. Any resolver
    failure other than "unresolvable" (exit 1) is an infrastructure bug and
    raises instead of silently weakening the cross-check.
    """
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "skills" / "parsidion" / "scripts" / "vault_resolve.py"),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode == 1:
        return None
    if result.returncode != 0:
        raise RuntimeError(
            f"vault_resolve.py failed unexpectedly (exit {result.returncode}): "
            f"{result.stderr.strip()[-400:]}"
        )
    vault = Path(result.stdout.strip())
    return vault if vault.is_dir() else None


def real_vault_titles() -> set[str]:
    """Collect real note titles so the served graph can be checked against them."""
    vault = resolve_real_vault()
    if vault is None:
        return set()
    titles: set[str] = set()
    for path in vault.rglob("*.md"):
        if ".trash" in path.parts or "Templates" in path.parts:
            continue
        titles.add(path.stem)
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:400]
        except OSError:
            continue
        for line in head.splitlines():
            if line.startswith("title:"):
                titles.add(line.split(":", 1)[1].strip().strip('"'))
                break
    return titles


def fetch_json(url: str, timeout: float = 10) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode())


# --- local server --------------------------------------------------------


class VisualizerServer:
    """Bounded production server against the fixture vault; killed on stop()."""

    def __init__(self, port: int, skip_build: bool = False) -> None:
        self.port = port
        self.skip_build = skip_build
        self.process: subprocess.Popen[bytes] | None = None
        self.fixture = Path(tempfile.mkdtemp(prefix="parsidion-share-fixture."))
        self.vault = self.fixture / "vault"
        self.config_home = self.fixture / "config"

    def start(self) -> None:
        write_fixture(self.vault)
        (self.config_home / "parsidion").mkdir(parents=True)
        if not self.skip_build:
            run(
                ["bun", "run", "build"],
                cwd=VISUALIZER,
                env={
                    **os.environ,
                    "NEXT_PUBLIC_SITE_URL": f"http://127.0.0.1:{self.port}",
                    "NEXT_TELEMETRY_DISABLED": "1",
                },
                timeout=BUILD_TIMEOUT,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        env = {
            **os.environ,
            # Both overrides point resolution at the fixture: XDG_CONFIG_HOME
            # hides the real vaults.yaml (its default entry would win over
            # VAULT_ROOT), and VAULT_ROOT supplies the fixture path.
            "XDG_CONFIG_HOME": str(self.config_home),
            "VAULT_ROOT": str(self.vault),
        }
        self.process = subprocess.Popen(
            ["bun", "run", "start", "--", "--port", str(self.port)],
            cwd=VISUALIZER,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + SERVER_TIMEOUT
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                out = (
                    self.process.stdout.read().decode(errors="replace")
                    if self.process.stdout
                    else ""
                )
                raise RuntimeError(f"visualizer server exited early:\n{out[-4000:]}")
            try:
                fetch_json(f"http://127.0.0.1:{self.port}/api/graph", timeout=2)
                return
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
                time.sleep(0.5)
        raise TimeoutError("visualizer server did not become ready")

    def verify_privacy(self) -> None:
        """The served graph must be exactly the fixture, with no real titles."""
        served = fetch_json(f"http://127.0.0.1:{self.port}/api/graph")
        served_ids = {node["id"] for node in served["nodes"]}
        expected_ids = {note["id"] for note in FIXTURE_NOTES}
        assert served_ids == expected_ids, (
            f"served graph ids do not match fixture: {sorted(served_ids)}"
        )
        served_labels = served_ids | {node["title"] for node in served["nodes"]}
        leaked = real_vault_titles() & served_labels
        assert not leaked, (
            f"real vault note titles leaked into the graph: {sorted(leaked)}"
        )
        print(f"privacy check ok: {len(served_ids)} fixture nodes, no real titles")

    def capture(self, out_path: Path) -> None:
        """Screenshot the rendered fixture graph through agentchrome.

        Headed Chrome: sigma.js WebGL does not produce pixels under headless
        SwiftShader (blank canvas), so the capture needs the real GPU.
        """
        run(
            ["agentchrome", "connect", "--launch"],
            timeout=60,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        try:
            run(
                [
                    "agentchrome",
                    "emulate",
                    "set",
                    "--viewport",
                    f"{WIDTH}x{HEIGHT}",
                    "--device-scale",
                    "2",
                ],
                timeout=30,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            run(
                ["agentchrome", "navigate", f"http://127.0.0.1:{self.port}/"],
                timeout=60,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            # The graph renders to a canvas, so presence of the canvas plus the
            # page-level fetch returning fixture data is the render signal.
            deadline = time.monotonic() + CAPTURE_TIMEOUT
            while time.monotonic() < deadline:
                probe = subprocess.run(
                    [
                        "agentchrome",
                        "js",
                        "exec",
                        "--code",
                        "(async () => {"
                        " const canvas = !!document.querySelector('canvas');"
                        " if (!canvas) return {ready: false};"
                        " const res = await fetch('/api/graph');"
                        " const graph = await res.json();"
                        " return {ready: true, nodes: graph.nodes.length,"
                        " ids: graph.nodes.map(n => n.id)};"
                        "})()",
                    ],
                    capture_output=True,
                    timeout=30,
                )
                state = json.loads(probe.stdout.decode(errors="replace"))
                if isinstance(state, dict) and "result" in state:
                    state = state["result"]
                if state.get("ready") and set(state.get("ids", [])) == {
                    note["id"] for note in FIXTURE_NOTES
                }:
                    break
                time.sleep(1.0)
            else:
                raise TimeoutError("fixture graph never became ready in the page")
            # Switch to graph mode: the default read pane's empty state covers
            # the always-mounted graph canvas with an opaque overlay.
            click = subprocess.run(
                [
                    "agentchrome",
                    "js",
                    "exec",
                    "--code",
                    "(async () => {"
                    " const span = [...document.querySelectorAll('span')]"
                    "   .find(e => e.textContent.trim() === 'Graph');"
                    " if (!span) return {clicked: false};"
                    " let el = span;"
                    " for (let i = 0; i < 3 && el; i++) { el = el.parentElement; if (el) el.click(); }"
                    " await new Promise(r => setTimeout(r, 500));"
                    " return {clicked: true,"
                    "  hintGone: !document.body.innerText.includes('Open a note from the sidebar')};"
                    "})()",
                ],
                capture_output=True,
                timeout=30,
                check=True,
            )
            mode = json.loads(click.stdout.decode(errors="replace"))
            if isinstance(mode, dict) and "result" in mode:
                mode = mode["result"]
            assert mode.get("clicked") and mode.get("hintGone"), (
                f"graph-mode toggle did not take effect: {mode}"
            )
            # The freshly launched window can throttle its render loop for a
            # few seconds (rAF measured at 2 frames/s right after launch);
            # wait until the sigma render loop is running at full rate.
            deadline = time.monotonic() + CAPTURE_TIMEOUT
            frames = 0
            while time.monotonic() < deadline:
                rate = subprocess.run(
                    [
                        "agentchrome",
                        "js",
                        "exec",
                        "--code",
                        "(async () => {let frames = 0; const t0 = performance.now();"
                        "const count = () => { frames++; if (performance.now() - t0 < 1000)"
                        " requestAnimationFrame(count); };"
                        "requestAnimationFrame(count);"
                        "await new Promise(r => setTimeout(r, 1100));"
                        "return {frames};})()",
                    ],
                    capture_output=True,
                    timeout=30,
                )
                frames = (
                    json.loads(rate.stdout.decode(errors="replace"))
                    .get("result", {})
                    .get("frames", 0)
                )
                if frames >= 30:
                    break
                time.sleep(2.0)
            else:
                raise TimeoutError(
                    f"render loop never reached full rate: {frames} frames/s"
                )
            # Let the force layout settle so node positions are deterministic
            # enough for the card, then capture at 2x for crispness.
            time.sleep(8)
            # Derive the canvas rect from the DOM: sampling only the sigma
            # canvas (I1 fix) means toolbar/sidebar/HUD chrome can never
            # satisfy the node-visibility gate.
            probe = subprocess.run(
                [
                    "agentchrome",
                    "js",
                    "exec",
                    "--code",
                    "(async () => {const c = document.querySelector('canvas');"
                    " if (!c) return {found: false};"
                    " const r = c.getBoundingClientRect();"
                    " const hud = [...document.querySelectorAll('div')]"
                    "  .filter(d => (d.innerText || '').includes('VAULT GRAPH'))"
                    "  .sort((a, b) =>"
                    "   (a.offsetWidth * a.offsetHeight) - (b.offsetWidth * b.offsetHeight))[0];"
                    " const hr = hud ? hud.getBoundingClientRect() : null;"
                    " return {found: true, x: r.x, y: r.y, w: r.width, h: r.height,"
                    "  hud: hr ? {x: hr.x, y: hr.y, w: hr.width, h: hr.height} : null};})()",
                ],
                capture_output=True,
                timeout=30,
            )
            rect = json.loads(probe.stdout.decode(errors="replace")).get("result", {})
            assert rect.get("found"), f"no canvas element to gate on: {rect}"
            canvas_rect = share_image_gate.gate_region(
                (
                    int(rect["x"]),
                    int(rect["y"]),
                    int(rect["w"]),
                    int(rect["h"]),
                ),
                viewport=(0, 0, WIDTH, HEIGHT),
                hud=(
                    (
                        int(rect["hud"]["x"]),
                        int(rect["hud"]["y"]),
                        int(rect["hud"]["w"]),
                        int(rect["hud"]["h"]),
                    )
                    if rect.get("hud")
                    else None
                ),
            )
            print(f"gated canvas region (css px): {canvas_rect}")
            self._capture_until_visible(out_path, canvas_rect)
        finally:
            run(
                ["agentchrome", "connect", "--disconnect"],
                timeout=30,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )

    def _capture_until_visible(
        self,
        out_path: Path,
        canvas_rect: tuple[int, int, int, int],
        attempts: int = 5,
    ) -> None:
        """Screenshot, gating on node pixels INSIDE the canvas rect only
        (I1 fix); retries while the compositor catches up. Chrome pixels in
        the toolbar/sidebar/HUD bands are excluded by the crop."""
        x, y, w, h = canvas_rect
        scale = 2  # capture runs at device scale 2
        crop_box = (x * scale, y * scale, (x + w) * scale, (y + h) * scale)
        for attempt in range(attempts):
            run(
                [
                    "agentchrome",
                    "page",
                    "screenshot",
                    "--file",
                    str(out_path),
                ],
                timeout=60,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            with Image.open(out_path) as screenshot:
                rgb = screenshot.convert("RGB")
            # Single crop mechanism (the gate module's own): same rect
            # exclusion as the tests exercise, no maxcolors cap.
            bx0, by0, bx1, by1 = crop_box
            colors = share_image_gate.crop_histogram(
                list(cast("list[tuple[int, int, int]]", rgb.getdata())),
                rgb.width,
                rgb.height,
                (bx0, by0, bx1 - bx0, by1 - by0),
            )
            bright = share_image_gate.bright_pixel_count(colors)
            if share_image_gate.canvas_gate_accepts(colors):
                print(
                    f"render check ok: {bright} bright canvas pixels "
                    f"on attempt {attempt + 1} (rect {crop_box})"
                )
                return
            print(
                f"attempt {attempt + 1}: only {bright} bright canvas pixels; retrying"
            )
            time.sleep(4.0)
        raise AssertionError(
            f"fixture graph never produced visible node pixels inside the canvas "
            f"region {crop_box} after {attempts} attempts — refusing to composite "
            f"a blank capture (I1 gate)"
        )

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        shutil.rmtree(self.fixture, ignore_errors=True)


# --- card rendering ------------------------------------------------------


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [
        "/System/Library/Fonts/SFNS.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
        if bold
        else "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
    return ImageFont.load_default()  # type: ignore[return-value]


def draw_graph_motif(
    draw: ImageDraw.ImageDraw, region: tuple[int, int, int, int]
) -> None:
    """Deterministic knowledge-graph decoration: fixed nodes and edges."""
    x0, y0, x1, y1 = region
    points = [(0.12, 0.30), (0.30, 0.62), (0.48, 0.25), (0.66, 0.55), (0.85, 0.32)]
    colors = [TEAL, GOLD, WHITE, TEAL, GOLD]
    coords = [(x0 + fx * (x1 - x0), y0 + fy * (y1 - y0)) for fx, fy in points]
    for (ax, ay), (bx, by) in zip(coords, coords[1:], strict=False):
        draw.line((ax, ay, bx, by), fill=(60, 72, 100), width=2)
    for (cx, cy), color in zip(coords, colors, strict=False):
        draw.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), fill=color)


def composited_visualizer_card(screenshot: Image.Image) -> Image.Image:
    """Title card above the product screenshot, both on the brand navy."""
    card = Image.new("RGB", (WIDTH, HEIGHT), NAVY)
    header_height = 175
    product = screenshot.convert("RGB")
    if product.size != (WIDTH, HEIGHT):
        product = product.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    card.paste(product, (0, header_height))
    card_draw = ImageDraw.Draw(card, "RGBA")
    card_draw.rectangle(
        (0, header_height - 40, WIDTH, header_height), fill=NAVY + (230,)
    )
    card_draw.line(
        (0, header_height, WIDTH, header_height), fill=(60, 72, 100), width=2
    )

    title_font = load_font(64, bold=True)
    subtitle_font = load_font(28)
    card_draw.text((60, 38), "Parsidion Visualizer", font=title_font, fill=WHITE)
    card_draw.text(
        (62, 120),
        "Explore your knowledge graph — notes, links, and structure at a glance",
        font=subtitle_font,
        fill=TEAL,
    )
    card_draw.line((60, 106, 360, 106), fill=TEAL, width=3)
    card_draw.text((WIDTH - 150, 38), "par", font=load_font(30, bold=True), fill=GOLD)
    return card


def docs_card() -> Image.Image:
    card = Image.new("RGB", (WIDTH, HEIGHT), NAVY)
    draw = ImageDraw.Draw(card, "RGBA")
    draw.rectangle((0, 0, WIDTH, 8), fill=TEAL)
    draw.rectangle((0, HEIGHT - 8, WIDTH, HEIGHT), fill=GOLD)
    draw_graph_motif(draw, (620, 60, 1180, 380))

    title_font = load_font(72, bold=True)
    body_font = load_font(30)
    small_font = load_font(24)
    draw.text((60, 110), "Parsidion", font=title_font, fill=WHITE)
    draw.text((60, 210), "Documentation", font=load_font(56, bold=True), fill=TEAL)
    draw.line((60, 300, 420, 300), fill=GOLD, width=3)
    draw.text(
        (60, 330),
        "Architecture, agents, and build-session guides",
        font=body_font,
        fill=WHITE,
    )
    draw.text(
        (60, 375),
        "for the agent-agnostic markdown knowledge vault",
        font=body_font,
        fill=WHITE,
    )
    draw.text((60, 470), "paulrobello.github.io/parsidion", font=small_font, fill=GOLD)
    return card


# --- output contract -----------------------------------------------------


def assert_contract(image: Image.Image, path: Path) -> None:
    assert image.size == (WIDTH, HEIGHT), (
        f"{path.name}: {image.size} != {(WIDTH, HEIGHT)}"
    )
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    data = buffer.getvalue()
    assert len(data) < MAX_BYTES, f"{path.name}: {len(data)} bytes exceeds {MAX_BYTES}"
    signature_ihdr = struct.unpack(">II", data[16:24])
    assert signature_ihdr == (WIDTH, HEIGHT), f"{path.name}: IHDR mismatch"
    path.write_bytes(data)
    print(f"wrote {path} ({len(data)} bytes, {WIDTH}x{HEIGHT})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=VIZ_PORT)
    parser.add_argument(
        "--skip-build", action="store_true", help="reuse an existing production build"
    )
    args = parser.parse_args()

    server = VisualizerServer(args.port, skip_build=args.skip_build)
    raw_shot = Path(tempfile.mkdtemp(prefix="parsidion-share-shot.")) / "raw.png"
    try:
        server.start()
        server.verify_privacy()
        server.capture(raw_shot)

        screenshot = Image.open(raw_shot)
        assert_contract(
            composited_visualizer_card(screenshot),
            ROOT / "visualizer/public/og-image.png",
        )
        assert_contract(docs_card(), ROOT / "docs/og-image.png")
    finally:
        server.stop()
        raw_shot.unlink(missing_ok=True)
        raw_shot.parent.rmdir()

    return 0


if __name__ == "__main__":
    sys.exit(main())
