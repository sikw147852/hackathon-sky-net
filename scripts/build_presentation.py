#!/usr/bin/env python3
"""Build Claudex × SkyNet Signal 7-slide presentation as Hybrid Native Vector PPTX."""
from __future__ import annotations

import argparse
import base64
from collections import deque
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from lxml import etree
from PIL import Image
from playwright.sync_api import sync_playwright
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt
import segno

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_PPTX = ROOT_DIR / "docs" / "SkyNet-Signal-presentation-template.pptx"
DEFAULT_OUTPUT_PPTX = ROOT_DIR / "docs" / "Claudex-SkyNet-Signal-presentation.pptx"
DEFAULT_OUTPUT_ODP = ROOT_DIR / "docs" / "Claudex-SkyNet-Signal-presentation.odp"
DEFAULT_VIDEO_PATH = ROOT_DIR / "docs" / "clodex-skynet-demo.mp4"
DEFAULT_QR_PNG_PATH = ROOT_DIR / "docs" / "skynet-live-demo-qr.png"
ARENA_REPORT_PATH = ROOT_DIR / "docs" / "arena-report.json"
SOFFICE_PATH = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")

SLIDE_W_PX = 1920
SLIDE_H_PX = 1080
SLIDE_W_IN = 13.333333
SLIDE_H_IN = 7.5

VIDEO_SLOT_PX = (72, 208, 1312, 738)

FONT_FAMILY = "Arial"

# Color palette synced with web_ui/static/tokens.css (Airy Soft Porcelain)
C_BG = "F3F6FB"
C_WHITE = "FFFFFF"
C_FG_STRONG = "141C2C"
C_FG = "2D3748"
C_FG_MUTED = "525D73"

C_BORDER = "DCE4F0"
C_BORDER_DIV = "CBD5E1"
C_NEUTRAL_BG = "F4F7FB"
C_NEUTRAL_BORDER = "E5ECF4"

C_ACCENT_TEXT = "0369A1"
C_ACCENT_BAR = "0284C7"
C_ACCENT_BG = "E8F4FC"
C_ACCENT_BORDER = "BAE0F7"

C_BUBBLE_CLIENT_BG = "E5F2FF"
C_BUBBLE_CLIENT_BORDER = "CCE4FA"

C_SUCCESS = "15803D"
C_SUCCESS_DOT = "16A34A"
C_SUCCESS_BG = "E6F7F0"
C_SUCCESS_BORDER = "B3E8D1"

C_WARN_BG = "FEF5E6"
C_WARN_BORDER = "F9DCAA"

C_DANGER_BG = "FDECEF"
C_DANGER_BORDER = "F8C4CF"

C_DARK_BORDER = "334155"
C_DARK_BLUE = "7DD3FC"
C_DARK_GREEN = "6EE7B7"
C_DARK_MUTED = "94A3B8"
C_DARK_TEXT = "E2E8F0"

CHROME_PATH = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
REMOTION_BIN_DIR = ROOT_DIR / "demo_studio" / "node_modules" / "@remotion" / "compositor-darwin-arm64"

# Exact project facts verified against repository code & test runs
DEFAULT_FACTS: dict[str, Any] = {
    "team_name": "Claudex",
    "pytest_passed": 145,
    "arena_passed": 36,
    "arena_total": 36,
    "unique_addresses": "27 580",
    "representative_name": "Курский Ростислав Евгеньевич",
    "representative_tg": "@sikw812",
    "representative_email": "rostkurskiy@gmail.com",
    "github_url": "github.com/sikw147852/hackathon-sky-net",
    "live_site_url": "https://skynet.89-125-81-58.sslip.io",
    "live_site_host": "skynet.89-125-81-58.sslip.io",
}


def px(val: float) -> Inches:
    """Convert 1920x1080 virtual coordinate pixels to slide Inches (1920 px == 13.333333 in)."""
    return Inches(val / 144.0)


def pt(val_px: float) -> Pt:
    """Convert 1920x1080 design font pixels to PowerPoint Pt (1 px == 0.5 pt)."""
    return Pt(val_px * 0.5)


def rgb(hex_str: str) -> RGBColor:
    return RGBColor.from_string(hex_str)


def load_facts() -> dict[str, Any]:
    facts = dict(DEFAULT_FACTS)
    if ARENA_REPORT_PATH.is_file():
        try:
            rep = json.loads(ARENA_REPORT_PATH.read_text(encoding="utf-8"))
            facts["arena_passed"] = int(rep.get("passed", facts["arena_passed"]))
            facts["arena_total"] = int(rep.get("total", facts["arena_total"]))
        except Exception:
            pass
    return facts


def _find_media_tool(name: str) -> tuple[str, dict[str, str]] | None:
    system_bin = shutil.which(name)
    if system_bin:
        return system_bin, os.environ.copy()
    local_bin = REMOTION_BIN_DIR / name
    if local_bin.is_file():
        env = os.environ.copy()
        prev = env.get("DYLD_LIBRARY_PATH", "")
        env["DYLD_LIBRARY_PATH"] = f"{REMOTION_BIN_DIR}:{prev}" if prev else str(REMOTION_BIN_DIR)
        return str(local_bin), env
    return None


def build_live_qr_png_bytes(url: str, out_png: Path | None = None) -> bytes:
    """Generate crisp lossless QR PNG for live demo URL."""
    qr = segno.make(url, error="M")
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=16, border=2, dark="#141c2c", light="#ffffff")
    png_bytes = buf.getvalue()
    if out_png is not None:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        out_png.write_bytes(png_bytes)
    return png_bytes


def extract_skynet_logo_png_bytes() -> tuple[bytes, int, int]:
    """Extract SkyNet telecom PNG logo from Slide 1, clear outer white background, and crop tightly."""
    if not TEMPLATE_PPTX.is_file():
        raise FileNotFoundError(f"Template PPTX not found: {TEMPLATE_PPTX}")
    prs = Presentation(str(TEMPLATE_PPTX))
    pics = [sh for sh in prs.slides[0].shapes if sh.shape_type == 13]
    raw_blob: bytes | None = None
    for sh in pics:
        if sh.image.ext.lower() == "png":
            raw_blob = sh.image.blob
            break
    if raw_blob is None:
        raise RuntimeError("SkyNet PNG logo not found in template Slide 1")

    im = Image.open(io.BytesIO(raw_blob)).convert("RGBA")
    w, h = im.size
    px_data = im.load()

    def is_outer_bg(r: int, g: int, b: int, a: int) -> bool:
        return a == 0 or (r >= 238 and g >= 238 and b >= 238 and (max(r, g, b) - min(r, g, b)) <= 12)

    visited = [[False] * w for _ in range(h)]
    q: deque[tuple[int, int]] = deque()

    for x in range(w):
        for y in (0, h - 1):
            if is_outer_bg(*px_data[x, y]):
                visited[y][x] = True
                q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            if not visited[y][x] and is_outer_bg(*px_data[x, y]):
                visited[y][x] = True
                q.append((x, y))

    # 4-connected BFS stops at closed green bar so white "telecom" lettering stays intact
    while q:
        cx, cy = q.popleft()
        px_data[cx, cy] = (0, 0, 0, 0)
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx]:
                if is_outer_bg(*px_data[nx, ny]):
                    visited[ny][nx] = True
                    q.append((nx, ny))

    # Soften 1px anti-aliased light fringe adjacent to cleared pixels
    fringe: list[tuple[int, int]] = []
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if visited[y][x]:
                continue
            r, g, b, a = px_data[x, y]
            if a > 0 and r >= 200 and g >= 200 and b >= 200 and (max(r, g, b) - min(r, g, b)) <= 16:
                if visited[y - 1][x] or visited[y + 1][x] or visited[y][x - 1] or visited[y][x + 1]:
                    fringe.append((x, y))
    for x, y in fringe:
        r, g, b, a = px_data[x, y]
        lum = (r + g + b) / 3.0
        new_a = max(0, min(a, int(a * (245.0 - lum) / 45.0)))
        px_data[x, y] = (r, g, b, new_a)

    bbox = im.getbbox()
    if bbox:
        pad = 6
        im = im.crop((max(0, bbox[0] - pad), max(0, bbox[1] - pad), min(w, bbox[2] + pad), min(h, bbox[3] + pad)))

    out_w, out_h = im.size
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue(), out_w, out_h


# Light-mode Glass Silk-Wave Orb renderer copied faithfully from web_ui/static/live-app.js
ORB_SCRIPT = r"""
function renderOrbCanvas(canvas, mode, phaseOffset) {
  const ctx = canvas.getContext("2d");
  const size = canvas.width;
  const cx = size / 2;
  const cy = size / 2;
  const R = size * 0.44;
  const t = phaseOffset || 1.75;

  const PALETTES = {
    voice: {
      rimLight: [2, 132, 199, 0.36],
      glow: [2, 132, 199, 0.16],
      lightMid: [[2, 132, 199, 1], [56, 189, 248, 1]],
      lightFront: [[3, 105, 161, 1], [14, 165, 233, 1]],
      amp: 1.08,
    },
    success: {
      rimLight: [21, 128, 61, 0.36],
      glow: [16, 185, 129, 0.17],
      lightMid: [[21, 128, 61, 1], [2, 132, 199, 1]],
      lightFront: [[22, 163, 74, 1], [16, 185, 129, 1]],
      amp: 0.92,
    },
  };

  const pal = PALETTES[mode] || PALETTES.voice;
  const rgba = (arr, boost = 0) =>
    `rgba(${arr[0]}, ${arr[1]}, ${arr[2]}, ${Math.max(0, Math.min(1, arr[3] + boost)).toFixed(3)})`;

  function drawSilkRibbon(cfg) {
    const { phase, freqA, freqB, ampTop, ampBot, thickness, colors, alpha, blurPx } = cfg;
    const steps = 96;
    const topPts = [];
    const botPts = [];
    for (let i = 0; i <= steps; i++) {
      const u = (i / steps) * 2 - 1;
      const x = cx + u * (R + 6);
      const envelope = 0.22 + 0.78 * Math.pow(Math.cos(u * Math.PI * 0.48), 0.75);
      const yCenter =
        Math.sin(u * freqA + t * 1.15 + phase) * ampTop * envelope +
        Math.cos(u * freqB - t * 0.85 + phase * 1.6) * ampBot * envelope;
      const halfThick =
        thickness *
        (0.35 + 0.65 * Math.pow(Math.cos(u * Math.PI * 0.46), 1.1)) *
        (0.75 + 0.25 * Math.sin(u * 2.6 + t * 1.4 + phase));
      topPts.push([x, cy + yCenter - halfThick]);
      botPts.push([x, cy + yCenter + halfThick]);
    }
    ctx.save();
    if (blurPx > 0 && "filter" in ctx) ctx.filter = `blur(${blurPx}px)`;
    ctx.globalAlpha = alpha;
    ctx.beginPath();
    ctx.moveTo(topPts[0][0], topPts[0][1]);
    for (let i = 1; i < topPts.length; i++) ctx.lineTo(topPts[i][0], topPts[i][1]);
    for (let i = botPts.length - 1; i >= 0; i--) ctx.lineTo(botPts[i][0], botPts[i][1]);
    ctx.closePath();
    const grad = ctx.createLinearGradient(cx - R, cy - 80, cx + R, cy + 80);
    grad.addColorStop(0, colors[0]);
    grad.addColorStop(0.5, colors[1]);
    grad.addColorStop(1, colors[0]);
    ctx.fillStyle = grad;
    ctx.fill();
    ctx.restore();
  }

  ctx.clearRect(0, 0, size, size);
  const scaleFactor = size / 488;
  const energy = pal.amp + 0.28;

  const auraRadius = R * 1.18;
  const outerGlow = ctx.createRadialGradient(cx, cy, R * 0.72, cx, cy, auraRadius);
  outerGlow.addColorStop(0, rgba(pal.glow, 0.08));
  outerGlow.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = outerGlow;
  ctx.beginPath();
  ctx.arc(cx, cy, auraRadius, 0, Math.PI * 2);
  ctx.fill();

  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.clip();

  const bgGrad = ctx.createRadialGradient(cx, cy - R * 0.36, 12 * scaleFactor, cx, cy, R);
  bgGrad.addColorStop(0, "#ffffff");
  bgGrad.addColorStop(0.58, "#f0f5fc");
  bgGrad.addColorStop(1, "#dbe6f5");
  ctx.fillStyle = bgGrad;
  ctx.fillRect(cx - R, cy - R, R * 2, R * 2);

  const midColors = pal.lightMid.map((c) => rgba(c));
  const frontColors = pal.lightFront.map((c) => rgba(c));

  drawSilkRibbon({
    phase: 0.3, freqA: 2.3, freqB: 3.4,
    ampTop: 42 * energy * scaleFactor, ampBot: 20 * energy * scaleFactor,
    thickness: 68 * (0.85 + energy * 0.25) * scaleFactor,
    colors: midColors, alpha: 0.20, blurPx: 26 * scaleFactor,
  });
  drawSilkRibbon({
    phase: 2.2, freqA: 2.8, freqB: 4.1,
    ampTop: 34 * energy * scaleFactor, ampBot: 16 * energy * scaleFactor,
    thickness: 44 * (0.8 + energy * 0.22) * scaleFactor,
    colors: midColors, alpha: 0.30, blurPx: 14 * scaleFactor,
  });
  drawSilkRibbon({
    phase: 0.0, freqA: 2.5, freqB: 3.7,
    ampTop: 40 * energy * scaleFactor, ampBot: 18 * energy * scaleFactor,
    thickness: 34 * (0.75 + energy * 0.25) * scaleFactor,
    colors: frontColors, alpha: 0.50, blurPx: 8 * scaleFactor,
  });
  drawSilkRibbon({
    phase: 0.08, freqA: 2.5, freqB: 3.7,
    ampTop: 40 * energy * scaleFactor, ampBot: 18 * energy * scaleFactor,
    thickness: 14 * scaleFactor,
    colors: ["#ffffff", frontColors[0]], alpha: 0.68, blurPx: 2 * scaleFactor,
  });

  const innerRim = ctx.createRadialGradient(cx, cy, R * 0.72, cx, cy, R);
  innerRim.addColorStop(0, "rgba(0,0,0,0)");
  innerRim.addColorStop(0.84, "rgba(0,0,0,0)");
  innerRim.addColorStop(1, "rgba(15, 23, 42, 0.08)");
  ctx.fillStyle = innerRim;
  ctx.fillRect(cx - R, cy - R, R * 2, R * 2);
  ctx.restore();

  const rimEdge = rgba(pal.rimLight, 0.14);
  const rimGrad = ctx.createLinearGradient(cx, cy - R, cx, cy + R);
  rimGrad.addColorStop(0, rimEdge);
  rimGrad.addColorStop(0.5, "rgba(15, 23, 42, 0.08)");
  rimGrad.addColorStop(1, rimEdge);
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.lineWidth = Math.max(2, 2.5 * scaleFactor);
  ctx.strokeStyle = rimGrad;
  ctx.stroke();
}
"""


def render_graphic_assets() -> tuple[bytes, dict[str, bytes]]:
    """Render pure graphic-only PNG assets (soft porcelain backdrop & Glass Silk-Wave Orbs)."""
    launch_kwargs: dict[str, Any] = {"headless": True}
    if CHROME_PATH.is_file():
        launch_kwargs["executable_path"] = str(CHROME_PATH)

    html_doc = f"""<!doctype html>
<html><head><meta charset="utf-8" />
<style>
  html, body {{
    margin: 0; padding: 0; width: 1920px; height: 1080px; overflow: hidden;
    background-color: #f3f6fb;
    background-image:
      radial-gradient(ellipse 75% 48% at 22% 0%, rgba(2, 132, 199, 0.085), transparent 62%),
      radial-gradient(ellipse 55% 42% at 84% 6%, rgba(16, 185, 129, 0.06), transparent 58%);
  }}
</style></head>
<body>
  <canvas id="orb_voice" width="720" height="720" style="display:none"></canvas>
  <canvas id="orb_success" width="720" height="720" style="display:none"></canvas>
  <script>
    {ORB_SCRIPT}
    renderOrbCanvas(document.getElementById("orb_voice"), "voice", 1.85);
    renderOrbCanvas(document.getElementById("orb_success"), "success", 1.50);
    window.__ORB_URLS__ = {{
      voice: document.getElementById("orb_voice").toDataURL("image/png"),
      success: document.getElementById("orb_success").toDataURL("image/png"),
    }};
  </script>
</body></html>"""

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch_kwargs)
        context = browser.new_context(viewport={"width": SLIDE_W_PX, "height": SLIDE_H_PX}, device_scale_factor=1)
        page = context.new_page()
        page.set_content(html_doc, wait_until="load")
        page.wait_for_timeout(50)
        backdrop_png = page.screenshot(type="png")
        orb_urls = page.evaluate("() => window.__ORB_URLS__")
        browser.close()

    orbs = {
        k: base64.b64decode(v.split(",", 1)[1])
        for k, v in orb_urls.items()
    }
    return backdrop_png, orbs


def prepare_ppt_video_and_poster(
    video_path: Path,
    work_dir: Path,
    poster_ts: float = 22.0,
) -> tuple[Path, Path | None, int]:
    """Transcode MP4 to 720p H.264 Main@4.1 yuv420p bt709 +faststart for Slide 4 slot & extract 1080p poster."""
    ffmpeg_info = _find_media_tool("ffmpeg")
    if ffmpeg_info is None:
        return video_path, None, 58666

    ffmpeg_bin, env = ffmpeg_info
    work_dir.mkdir(parents=True, exist_ok=True)
    compat_mp4 = work_dir / "embedded_demo.mp4"
    poster_png = work_dir / "poster.png"

    def _encode(crf: int) -> None:
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                str(video_path),
                "-vf",
                "scale=1280:720:flags=lanczos",
                "-c:v",
                "libx264",
                "-profile:v",
                "main",
                "-level:v",
                "4.1",
                "-pix_fmt",
                "yuv420p",
                "-color_range",
                "tv",
                "-colorspace",
                "bt709",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-r",
                "30",
                "-crf",
                str(crf),
                "-preset",
                "medium",
                "-movflags",
                "+faststart",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-ar",
                "48000",
                "-ac",
                "2",
                str(compat_mp4),
            ],
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    # Native 720p matches Slide 4 window (1312x738) and keeps PPTX + standalone MP4 combined <= 20 MB
    _encode(25)
    if compat_mp4.stat().st_size > 7_000_000:
        _encode(27)
    if compat_mp4.stat().st_size > 7_800_000:
        _encode(29)

    # Full 1080p representative poster frame (no downscale)
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-ss",
            f"{poster_ts:.2f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            str(poster_png),
        ],
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    dur_ms = 58666
    ffprobe_info = _find_media_tool("ffprobe")
    if ffprobe_info is not None:
        ffprobe_bin, probe_env = ffprobe_info
        probe = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(compat_mp4),
            ],
            env=probe_env,
            capture_output=True,
            text=True,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            try:
                dur_ms = max(1000, int(round(float(probe.stdout.strip()) * 1000)))
            except ValueError:
                pass

    return compat_mp4, (poster_png if poster_png.is_file() else None), dur_ms


# ─── Native OOXML Drawing Helpers ────────────────────────────────────────────
def _clear_theme_effect(shape: Any) -> None:
    """Disable default theme shadow effectRef='2' inherited from add_shape()."""
    sp = shape._element
    style = sp.find(qn("p:style"))
    if style is not None:
        eff_ref = style.find(qn("a:effectRef"))
        if eff_ref is not None:
            eff_ref.set("idx", "0")


def _add_soft_shadow(shape: Any, dark: bool = False) -> None:
    """Attach soft DrawingML outer shadow cleanly inside <p:spPr><a:effectLst>."""
    _clear_theme_effect(shape)
    shape.shadow.inherit = False
    spPr = shape._element.spPr
    effectLst = spPr.find(qn("a:effectLst"))
    if effectLst is None:
        effectLst = etree.Element(qn("a:effectLst"))
        extLst = spPr.find(qn("a:extLst"))
        if extLst is not None:
            spPr.insert(list(spPr).index(extLst), effectLst)
        else:
            spPr.append(effectLst)
    else:
        for child in list(effectLst):
            effectLst.remove(child)

    alpha = "16000" if dark else "5500"
    blur = "190500" if dark else "152400"
    dist = "44450" if dark else "31750"
    outer_shdw = etree.SubElement(
        effectLst,
        qn("a:outerShdw"),
        blurRad=blur,
        dist=dist,
        dir="5400000",
        algn="ctr",
        rotWithShape="0",
    )
    srgb_clr = etree.SubElement(outer_shdw, qn("a:srgbClr"), val="0F172A")
    etree.SubElement(srgb_clr, qn("a:alpha"), val=alpha)


def _set_linear_gradient(shape: Any, stops: list[tuple[int, str]], angle_deg: float = 0.0) -> None:
    """Replace solidFill with DrawingML linear gradient keeping ECMA-376 child order."""
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(stops[0][1])
    spPr = shape._element.spPr
    solid = spPr.find(qn("a:solidFill"))
    ang = int(round(angle_deg * 60000))
    gs_xml = "".join(f'<a:gs pos="{int(pos * 1000)}"><a:srgbClr val="{hx}"/></a:gs>' for pos, hx in stops)
    grad = etree.fromstring(
        f'<a:gradFill xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:gsLst>{gs_xml}</a:gsLst><a:lin ang="{ang}" scaled="1"/></a:gradFill>'
    )
    if solid is not None:
        idx = list(spPr).index(solid)
        spPr.remove(solid)
        spPr.insert(idx, grad)
    else:
        ln = spPr.find(qn("a:ln"))
        if ln is not None:
            spPr.insert(list(spPr).index(ln), grad)
        else:
            spPr.append(grad)


def _set_dark_gradient(shape: Any) -> None:
    """Replace solidFill with monochrome pro dark navy gradient (#1E293B -> #0F172A)."""
    _set_linear_gradient(shape, [(0, "1E293B"), (100, "0F172A")], angle_deg=135.0)


def _set_round_radius(shape: Any, w_px: float, h_px: float, radius_px: float) -> None:
    if len(shape.adjustments) > 0 and min(w_px, h_px) > 0:
        shape.adjustments[0] = min(0.5, radius_px / min(w_px, h_px))


def add_rect(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill_hex: str,
    border_hex: str | None = None,
    border_pt: float = 0.75,
) -> Any:
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, px(x), px(y), px(w), px(h))
    _clear_theme_effect(shape)
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill_hex)
    if border_hex is not None:
        shape.line.color.rgb = rgb(border_hex)
        shape.line.width = Pt(border_pt)
    else:
        shape.line.fill.background()
    shape.shadow.inherit = False
    return shape


def add_oval(slide: Any, x: float, y: float, d: float, *, fill_hex: str) -> Any:
    shape = slide.shapes.add_shape(MSO_SHAPE.OVAL, px(x), px(y), px(d), px(d))
    _clear_theme_effect(shape)
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill_hex)
    shape.line.fill.background()
    shape.shadow.inherit = False
    return shape


def add_bento(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    dark: bool = False,
    fill_hex: str = C_WHITE,
    border_hex: str = C_BORDER,
    border_pt: float = 0.85,
    radius_px: float = 24,
    shadow: bool = True,
) -> Any:
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, px(x), px(y), px(w), px(h))
    _clear_theme_effect(shape)
    _set_round_radius(shape, w, h, radius_px)
    if dark:
        _set_dark_gradient(shape)
        shape.line.color.rgb = rgb(C_DARK_BORDER)
        shape.line.width = Pt(border_pt)
    else:
        shape.fill.solid()
        shape.fill.fore_color.rgb = rgb(fill_hex)
        shape.line.color.rgb = rgb(border_hex)
        shape.line.width = Pt(border_pt)
    if shadow:
        _add_soft_shadow(shape, dark=dark)
    else:
        shape.shadow.inherit = False
    return shape


def add_tile(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill_hex: str,
    border_hex: str | None = None,
    border_pt: float = 0.75,
    radius_px: float = 16,
) -> Any:
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, px(x), px(y), px(w), px(h))
    _clear_theme_effect(shape)
    _set_round_radius(shape, w, h, radius_px)
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill_hex)
    if border_hex is not None:
        shape.line.color.rgb = rgb(border_hex)
        shape.line.width = Pt(border_pt)
    else:
        shape.line.fill.background()
    shape.shadow.inherit = False
    return shape


def add_text(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    paragraphs: list[dict[str, Any]],
    *,
    valign: MSO_ANCHOR = MSO_ANCHOR.TOP,
    margin_px: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> Any:
    """Create native PPTX text box with crisp Arial vector runs."""
    tb = slide.shapes.add_textbox(px(x), px(y), px(w), px(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = valign
    ml, mr, mt, mb = margin_px
    tf.margin_left = px(ml)
    tf.margin_right = px(mr)
    tf.margin_top = px(mt)
    tf.margin_bottom = px(mb)

    for p_idx, p_spec in enumerate(paragraphs):
        p = tf.paragraphs[0] if p_idx == 0 else tf.add_paragraph()
        p.alignment = p_spec.get("align", PP_ALIGN.LEFT)
        if "line_spacing" in p_spec:
            p.line_spacing = p_spec["line_spacing"]
        if "space_before_px" in p_spec:
            p.space_before = pt(p_spec["space_before_px"])
        if "space_after_px" in p_spec:
            p.space_after = pt(p_spec["space_after_px"])
        for run_spec in p_spec["runs"]:
            text, size_px, bold, color_hex = run_spec[:4]
            link_url = run_spec[4] if len(run_spec) > 4 else None
            r = p.add_run()
            r.text = text
            r.font.name = FONT_FAMILY
            r.font.size = pt(size_px)
            r.font.bold = bold
            r.font.color.rgb = rgb(color_hex)
            if link_url:
                r.hyperlink.address = link_url
    return tb


def add_pill(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    text: str,
    *,
    fill_hex: str,
    border_hex: str,
    text_hex: str,
    font_px: float = 17,
    bold: bool = True,
    shadow: bool = False,
) -> Any:
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, px(x), px(y), px(w), px(h))
    _clear_theme_effect(shape)
    _set_round_radius(shape, w, h, h / 2.0)
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill_hex)
    shape.line.color.rgb = rgb(border_hex)
    shape.line.width = Pt(0.75)
    if shadow:
        _add_soft_shadow(shape, dark=False)
    else:
        shape.shadow.inherit = False
    tf = shape.text_frame
    tf.word_wrap = False
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = px(8)
    tf.margin_right = px(8)
    tf.margin_top = px(0)
    tf.margin_bottom = px(0)
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = text
    r.font.name = FONT_FAMILY
    r.font.size = pt(font_px)
    r.font.bold = bold
    r.font.color.rgb = rgb(text_hex)
    return shape


def add_topbar(
    slide: Any,
    logo_bytes: bytes,
    logo_aspect: float,
    slide_num: str,
) -> None:
    logo_h = 36.0
    logo_w = logo_h * logo_aspect
    slide.shapes.add_picture(io.BytesIO(logo_bytes), px(72), px(46), height=px(logo_h))
    div_x = 72 + logo_w + 16
    add_rect(slide, div_x, 53, 1.5, 22, fill_hex=C_BORDER_DIV)
    add_text(
        slide,
        div_x + 16,
        46,
        240,
        36,
        [{"runs": [("SkyNet Signal", 21, True, C_FG_STRONG)]}],
        valign=MSO_ANCHOR.MIDDLE,
    )
    add_pill(
        slide,
        1732,
        46,
        116,
        36,
        slide_num,
        fill_hex=C_WHITE,
        border_hex=C_BORDER,
        text_hex=C_FG_STRONG,
        font_px=17,
        bold=True,
        shadow=True,
    )


def add_slide_title(slide: Any, title: str) -> None:
    add_text(
        slide,
        72,
        104,
        1776,
        76,
        [{"runs": [(title, 54, True, C_FG_STRONG)]}],
        valign=MSO_ANCHOR.MIDDLE,
    )


# ─── ECMA-376 Valid Universal Video Timing (Autoplay + Click TogglePause) ────
def _set_universal_video_timing(slide: Any, shape_id: int) -> None:
    """Write valid ECMA-376 <p:timing> with <p:cBhvr> for autoplay & click togglePause."""
    sld = slide._element
    p_ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
    existing = sld.find(f"{{{p_ns}}}timing")
    if existing is not None:
        sld.remove(existing)

    timing_xml = f"""
    <p:timing xmlns:p="{p_ns}">
      <p:tnLst>
        <p:par>
          <p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot">
            <p:childTnLst>
              <p:seq concurrent="1" nextAc="seek">
                <p:cTn id="2" dur="indefinite" nodeType="mainSeq">
                  <p:childTnLst>
                    <p:par>
                      <p:cTn id="3" fill="hold">
                        <p:stCondLst><p:cond delay="0"/></p:stCondLst>
                        <p:childTnLst>
                          <p:par>
                            <p:cTn id="4" fill="hold">
                              <p:stCondLst><p:cond delay="0"/></p:stCondLst>
                              <p:childTnLst>
                                <p:par>
                                  <p:cTn id="5" presetID="1" presetClass="mediacall" presetSubtype="0" fill="hold" nodeType="afterEffect">
                                    <p:stCondLst><p:cond delay="0"/></p:stCondLst>
                                    <p:childTnLst>
                                      <p:cmd type="call" cmd="playFrom(0.0)">
                                        <p:cBhvr>
                                          <p:cTn id="6" dur="1" fill="hold"/>
                                          <p:tgtEl><p:spTgt spid="{shape_id}"/></p:tgtEl>
                                        </p:cBhvr>
                                      </p:cmd>
                                    </p:childTnLst>
                                  </p:cTn>
                                </p:par>
                              </p:childTnLst>
                            </p:cTn>
                          </p:par>
                        </p:childTnLst>
                      </p:cTn>
                    </p:par>
                  </p:childTnLst>
                </p:cTn>
                <p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst>
                <p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst>
              </p:seq>
              <p:seq concurrent="1" nextAc="seek">
                <p:cTn id="7" restart="whenNotActive" fill="hold" evtFilter="cancelBubble" nodeType="interactiveSeq">
                  <p:stCondLst>
                    <p:cond evt="onClick" delay="0"><p:tgtEl><p:spTgt spid="{shape_id}"/></p:tgtEl></p:cond>
                  </p:stCondLst>
                  <p:endSync evt="end" delay="0"><p:rtn val="all"/></p:endSync>
                  <p:childTnLst>
                    <p:par>
                      <p:cTn id="8" fill="hold">
                        <p:stCondLst><p:cond delay="0"/></p:stCondLst>
                        <p:childTnLst>
                          <p:par>
                            <p:cTn id="9" fill="hold">
                              <p:stCondLst><p:cond delay="0"/></p:stCondLst>
                              <p:childTnLst>
                                <p:par>
                                  <p:cTn id="10" presetID="2" presetClass="mediacall" presetSubtype="0" fill="hold" nodeType="clickEffect">
                                    <p:stCondLst><p:cond delay="0"/></p:stCondLst>
                                    <p:childTnLst>
                                      <p:cmd type="call" cmd="togglePause">
                                        <p:cBhvr>
                                          <p:cTn id="11" dur="1" fill="hold"/>
                                          <p:tgtEl><p:spTgt spid="{shape_id}"/></p:tgtEl>
                                        </p:cBhvr>
                                      </p:cmd>
                                    </p:childTnLst>
                                  </p:cTn>
                                </p:par>
                              </p:childTnLst>
                            </p:cTn>
                          </p:par>
                        </p:childTnLst>
                      </p:cTn>
                    </p:par>
                  </p:childTnLst>
                </p:cTn>
                <p:nextCondLst>
                  <p:cond evt="onClick" delay="0"><p:tgtEl><p:spTgt spid="{shape_id}"/></p:tgtEl></p:cond>
                </p:nextCondLst>
              </p:seq>
              <p:video>
                <p:cMediaNode vol="100000" showWhenStopped="1">
                  <p:cTn id="12" fill="hold" display="0">
                    <p:stCondLst><p:cond delay="indefinite"/></p:stCondLst>
                    <p:endCondLst><p:cond evt="onStopAudio" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:endCondLst>
                  </p:cTn>
                  <p:tgtEl><p:spTgt spid="{shape_id}"/></p:tgtEl>
                </p:cMediaNode>
              </p:video>
            </p:childTnLst>
          </p:cTn>
        </p:par>
      </p:tnLst>
    </p:timing>
    """
    sld.append(etree.fromstring(timing_xml))


def build_speaker_notes(facts: dict[str, Any]) -> list[str]:
    f = facts
    team = f["team_name"]
    return [
        (
            f"Слайд 1 (0:00–0:15): Привет! Команда {team}, задача SkyNet Signal — подбор домашнего интернета и оформление заявки. "
            "Наш голосовой ИИ-консультант SkyNet Оператор переводит бытовой запрос нового клиента в 1–2 точных тарифа с ценой после акции "
            "и передаёт специалистам готовую карточку в CRM."
        ),
        (
            "Слайд 2 (0:15–0:30): Клиент приходит с живым запросом вроде «Комендантский 32, к. 1, вдвоём на удалёнке, созвоны и 4K, старый роутер». "
            "SkyNet Оператор за 6 шагов проверяет дом, подбирает тариф с ценой после акции, предупреждает про роутер и заводит заявку — "
            "а при неизвестном доме или корпусе передаёт запрос человеку на проверку адреса."
        ),
        (
            "Слайд 3 (0:30–0:55): Главный принцип: «LLM ведёт речь, код считает факты». За живую речь отвечает GPT-5.4 mini, голос синтезирует ElevenLabs, "
            f"а распознавание речи GigaAM-v3 работает локально на нашем сервере за 0 ₽/мин. Все {f['unique_addresses']} адресов и цены считает только код."
        ),
        (
            f"Слайд 4 (0:55–2:00): Посмотрим минуту живого звонка с нашим оператором. Также справа размещён QR-код ({f['live_site_url']}) — "
            "жюри может прямо сейчас навести камеру и поговорить со SkyNet Оператором вживую. "
            "Примечание для Google Презентаций: при импорте .pptx Google Slides превращает локальные MP4 в картинку, поэтому при показе из Google Slides вставьте docs/clodex-skynet-demo.mp4 через Вставка → Видео → Google Диск."
        ),
        (
            "Слайд 5 (2:00–2:30): Реальный сложный кейс: клиент назвал Парашютную, 18, корпус 1, а затем поправился «Переезжаю во второй корпус!». "
            "Раньше агент не понимал такую поправку без повтора улицы и оставлял заявку на 1-й корпус. Мы добавили распознавание смены корпуса и сброс старого адреса — "
            f"теперь вместо ложной заявки сразу оформляется проверка. Это подтверждено на {f['arena_passed']} из {f['arena_total']} сценариях и закреплено в {f['pytest_passed']} автотестах."
        ),
        (
            "Слайд 6 (2:30–2:50): Эффект для SkyNet — рост конверсии за счёт ответа 24/7, быстрое оформление заявки за 1–2 минуты и снижение нагрузки на колл-центр. "
            "Проверить это можно за 1–2 недели в пилоте на сайте или части звонков — от SkyNet нужен только доступ к базе адресов и передаче заявок в CRM. "
            "В демо используется веб-сокет и учебная очередь SQLite; в пилоте они без переписывания ядра заменяются на SIP-шлюз, API биллинга и CRM SkyNet в РФ."
        ),
        (
            f"Слайд 7 (2:50–3:00): Команда {team}. Контакт: {f['representative_name']}, "
            f"Telegram {f['representative_tg']}, {f['representative_email']}. Спасибо, готовы к вопросам жюри!"
        ),
    ]


# ─── Individual Native Vector Slides ─────────────────────────────────────────
def _build_slide_1(slide: Any, assets: dict[str, Any], facts: dict[str, Any]) -> None:
    logo_bytes, logo_aspect = assets["logo"]
    orb_voice = assets["orbs"]["voice"]

    # Left Hero Column (x=72..968)
    logo_h = 62.0
    logo_w = logo_h * logo_aspect
    slide.shapes.add_picture(io.BytesIO(logo_bytes), px(72), px(58), height=px(logo_h))
    add_pill(
        slide,
        72 + logo_w + 22,
        68,
        166,
        42,
        "SkyNet Signal",
        fill_hex=C_ACCENT_BG,
        border_hex=C_ACCENT_BORDER,
        text_hex=C_ACCENT_TEXT,
        font_px=18,
    )

    add_text(
        slide,
        72,
        168,
        900,
        152,
        [
            {"runs": [("SkyNet Оператор", 72, True, C_FG_STRONG)], "space_after_px": 10},
            {"runs": [("Голосовой ИИ-консультант", 36, True, C_ACCENT_TEXT)]},
        ],
    )

    # Chosen Task Card
    add_bento(slide, 72, 360, 896, 134, radius_px=24)
    add_text(
        slide,
        104,
        384,
        832,
        92,
        [
            {"runs": [("ВЫБРАННАЯ ЗАДАЧА", 15, True, C_ACCENT_TEXT)], "space_after_px": 10},
            {"runs": [("Подбор домашнего интернета и оформление заявки", 29, True, C_FG_STRONG)]},
        ],
    )

    # Two Value Bullets
    add_oval(slide, 76, 550, 12, fill_hex=C_ACCENT_BAR)
    add_text(
        slide,
        104,
        536,
        860,
        74,
        [
            {
                "line_spacing": 1.32,
                "runs": [
                    ("Клиенту: ", 23, True, C_FG_STRONG),
                    ("подбор тарифа в живом разговоре с ценой сейчас и после акции вместо формы на сайте.", 23, False, C_FG),
                ],
            }
        ],
    )

    add_oval(slide, 76, 650, 12, fill_hex=C_SUCCESS_DOT)
    add_text(
        slide,
        104,
        636,
        860,
        74,
        [
            {
                "line_spacing": 1.32,
                "runs": [
                    ("SkyNet: ", 23, True, C_FG_STRONG),
                    ("готовая заявка в CRM с проверенным домом, роутером и контактами.", 23, False, C_FG),
                ],
            }
        ],
    )

    # Bottom Team Card
    add_bento(slide, 72, 900, 896, 124, radius_px=24)
    add_text(
        slide,
        104,
        922,
        832,
        82,
        [
            {"runs": [("КОМАНДА", 14, True, C_ACCENT_TEXT)], "space_after_px": 6},
            {"runs": [(facts["team_name"], 36, True, C_FG_STRONG)]},
        ],
    )

    # Right Hero Product Card (x=1016..1848, y=54..1024)
    add_bento(slide, 1016, 54, 832, 970, radius_px=26)
    add_oval(slide, 1054, 103, 12, fill_hex=C_SUCCESS_DOT)
    add_text(
        slide,
        1078,
        88,
        420,
        42,
        [{"runs": [("SkyNet Оператор", 26, True, C_FG_STRONG)]}],
        valign=MSO_ANCHOR.MIDDLE,
    )
    add_pill(
        slide,
        1670,
        90,
        142,
        38,
        "✓ В эфире",
        fill_hex=C_SUCCESS_BG,
        border_hex=C_SUCCESS_BORDER,
        text_hex=C_SUCCESS,
        font_px=17,
    )

    # Exact Glass Silk-Wave Voice Orb
    slide.shapes.add_picture(io.BytesIO(orb_voice), px(1296), px(168), width=px(272), height=px(272))

    # Client Bubble
    add_tile(slide, 1110, 488, 702, 146, fill_hex=C_BUBBLE_CLIENT_BG, border_hex=C_BUBBLE_CLIENT_BORDER, radius_px=20)
    add_text(
        slide,
        1136,
        506,
        652,
        114,
        [
            {"runs": [("КЛИЕНТ", 14, True, C_FG_MUTED)], "space_after_px": 6},
            {
                "line_spacing": 1.32,
                "runs": [("«Вдвоём на удалёнке, созвоны и 4K. Комендантский 32, к. 1. Что подключить?»", 23, True, C_FG_STRONG)],
            },
        ],
    )

    # Agent Reply with Left Sky-Blue Bar
    add_rect(slide, 1054, 676, 4, 124, fill_hex=C_ACCENT_BAR)
    add_text(
        slide,
        1076,
        674,
        734,
        130,
        [
            {"runs": [("SKYNET ОПЕРАТОР", 14, True, C_FG_MUTED)], "space_after_px": 6},
            {
                "line_spacing": 1.32,
                "runs": [
                    ("«Хочу СкайНэт 400", 23, True, C_FG_STRONG),
                    (": 575 ₽ по акции, потом 1 700 ₽ или от 850 ₽ по абонементу.»", 23, False, C_FG_STRONG),
                ],
            },
        ],
    )

    # Bottom Tariff Preview Pill-Bar (soft horizontal green match gradient + Ideal badge)
    tariff_bar = add_tile(slide, 1054, 858, 756, 122, fill_hex=C_NEUTRAL_BG, border_hex=C_SUCCESS_BORDER, radius_px=18)
    _set_linear_gradient(tariff_bar, [(0, "D7F3E6"), (84, "EBF9F2"), (96, C_NEUTRAL_BG), (100, C_NEUTRAL_BG)], angle_deg=0.0)
    add_text(
        slide,
        1082,
        878,
        540,
        84,
        [
            {"runs": [("Хочу СкайНэт 400 · 400 Мбит/с", 23, True, C_FG_STRONG)], "space_after_px": 6},
            {"runs": [("Цена сейчас и после акции рассчитана точно", 17, False, C_FG_MUTED)]},
        ],
    )
    add_pill(
        slide,
        1652,
        899,
        134,
        40,
        "Идеально",
        fill_hex=C_SUCCESS_BG,
        border_hex=C_SUCCESS_BORDER,
        text_hex=C_SUCCESS,
        font_px=17,
    )


def _build_slide_2(slide: Any, assets: dict[str, Any]) -> None:
    logo_bytes, logo_aspect = assets["logo"]
    add_topbar(slide, logo_bytes, logo_aspect, "02 / 07")
    add_slide_title(slide, "Как решали задачу")

    # Left Card: Input Data
    add_bento(slide, 72, 206, 788, 822)
    add_text(slide, 110, 240, 712, 46, [{"runs": [("Исходные данные", 34, True, C_FG_STRONG)]}])

    add_tile(slide, 110, 314, 712, 248, fill_hex=C_BUBBLE_CLIENT_BG, border_hex=C_BUBBLE_CLIENT_BORDER, radius_px=20)
    add_text(
        slide,
        142,
        340,
        648,
        200,
        [
            {
                "line_spacing": 1.38,
                "runs": [
                    (
                        "«Комендантский проспект, 32, корпус 1. Вдвоём с женой на удалёнке, "
                        "постоянные созвоны, вечером фильмы в 4K. Роутер старенький.»",
                        26,
                        True,
                        C_FG_STRONG,
                    )
                ],
            }
        ],
    )

    facts_rows = [
        ("Адрес", "Комендантский пр., 32 к. 1"),
        ("Нагрузка", "2 чел., созвоны и 4K"),
        ("Оборудование", "Старый роутер"),
    ]
    for i, (k, v) in enumerate(facts_rows):
        ry = 602 + i * 116
        add_tile(slide, 110, ry, 712, 92, fill_hex=C_NEUTRAL_BG, border_hex=C_NEUTRAL_BORDER, radius_px=16)
        add_text(slide, 136, ry + 26, 220, 40, [{"runs": [(k, 23, True, C_FG_MUTED)]}], valign=MSO_ANCHOR.MIDDLE)
        add_text(
            slide,
            356,
            ry + 26,
            440,
            40,
            [{"align": PP_ALIGN.RIGHT, "runs": [(v, 23, True, C_FG_STRONG)]}],
            valign=MSO_ANCHOR.MIDDLE,
        )

    # Right Top Card: Agent Actions
    add_bento(slide, 884, 206, 964, 460)
    add_text(slide, 922, 240, 888, 46, [{"runs": [("Действия агента", 34, True, C_FG_STRONG)]}])

    steps = [
        ("1. ", "Проверка дома"),
        ("2. ", "Задачи семьи"),
        ("3. ", "1–2 тарифа"),
        ("4. ", "Роутер"),
        ("5. ", "Согласие"),
        ("6. ", "Заявка"),
    ]
    for idx, (num, label) in enumerate(steps):
        col = idx % 3
        row = idx // 3
        tx = 922 + col * 300
        ty = 310 + row * 94
        add_tile(slide, tx, ty, 286, 78, fill_hex=C_SUCCESS_BG, border_hex=C_SUCCESS_BORDER, radius_px=16)
        add_text(
            slide,
            tx + 18,
            ty + 18,
            250,
            42,
            [{"runs": [(num, 22, True, C_SUCCESS), (label, 22, True, C_FG_STRONG)]}],
            valign=MSO_ANCHOR.MIDDLE,
        )

    add_tile(slide, 922, 514, 888, 114, fill_hex=C_WARN_BG, border_hex=C_WARN_BORDER, radius_px=16)
    add_text(
        slide,
        948,
        532,
        836,
        82,
        [
            {
                "line_spacing": 1.34,
                "runs": [
                    ("Когда нужен человек: ", 21, True, C_FG_STRONG),
                    ("если дома или корпуса нет в базе — оператор передаёт запрос на проверку адреса.", 21, False, C_FG_STRONG),
                ],
            }
        ],
    )

    # Right Bottom Dark Card: What Humans Get
    add_bento(slide, 884, 690, 964, 338, dark=True)
    add_text(slide, 922, 724, 888, 46, [{"runs": [("Что получает человек", 34, True, C_WHITE)]}])

    add_text(
        slide,
        922,
        796,
        412,
        180,
        [
            {"runs": [("Клиент", 21, True, C_DARK_BLUE)], "space_after_px": 10},
            {
                "line_spacing": 1.36,
                "runs": [("Понятную цену сейчас и после акции, совет по роутеру и номер заявки.", 22, False, C_DARK_TEXT)],
            },
        ],
    )
    add_rect(slide, 1364, 796, 1.5, 174, fill_hex="475569")
    add_text(
        slide,
        1396,
        796,
        414,
        180,
        [
            {"runs": [("Специалист SkyNet", 21, True, C_DARK_GREEN)], "space_after_px": 10},
            {
                "line_spacing": 1.36,
                "runs": [("Готовую карточку в CRM с корпусом, тарифом, роутером и контактами.", 22, False, C_DARK_TEXT)],
            },
        ],
    )


def _build_slide_3(slide: Any, assets: dict[str, Any], facts: dict[str, Any]) -> None:
    logo_bytes, logo_aspect = assets["logo"]
    add_topbar(slide, logo_bytes, logo_aspect, "03 / 07")
    add_slide_title(slide, "Какие технологии использовали")

    # Top-Left: Model Stack (x=72..1068, y=206..604)
    add_bento(slide, 72, 206, 996, 398)
    add_text(slide, 110, 238, 920, 44, [{"runs": [("Модель", 34, True, C_FG_STRONG)]}])

    models = [
        ("GPT-5.4 mini", "живой диалог и понимание запроса", C_ACCENT_BG, C_ACCENT_BORDER),
        ("GigaAM-v3", "локальное распознавание речи", C_SUCCESS_BG, C_SUCCESS_BORDER),
        ("ElevenLabs", "синтез живого голоса", C_NEUTRAL_BG, C_NEUTRAL_BORDER),
    ]
    for i, (m_name, m_role, bg_hex, brd_hex) in enumerate(models):
        ry = 306 + i * 90
        add_tile(slide, 110, ry, 920, 74, fill_hex=bg_hex, border_hex=brd_hex, radius_px=16)
        add_text(slide, 134, ry + 16, 260, 42, [{"runs": [(m_name, 24, True, C_FG_STRONG)]}], valign=MSO_ANCHOR.MIDDLE)
        add_text(
            slide,
            394,
            ry + 16,
            612,
            42,
            [{"align": PP_ALIGN.RIGHT, "runs": [(m_role, 21, False, C_FG)]}],
            valign=MSO_ANCHOR.MIDDLE,
        )

    # Top-Right Dark Card: Local STT (x=1092..1848, y=206..604)
    add_bento(slide, 1092, 206, 756, 398, dark=True)
    add_text(
        slide,
        1130,
        238,
        680,
        326,
        [
            {"runs": [("Локальный STT", 34, True, C_WHITE)], "space_after_px": 22},
            {"runs": [("0 ₽ / мин", 74, True, C_DARK_BLUE)], "space_after_px": 20},
            {
                "line_spacing": 1.36,
                "runs": [("Распознавание речи и пауз работает на нашем сервере без платы за каждую минуту.", 23, False, C_DARK_TEXT)],
            },
        ],
    )

    # Bottom-Left: Data & Tools (x=72..1068, y=628..1028)
    add_bento(slide, 72, 628, 996, 400)
    add_text(
        slide,
        110,
        662,
        920,
        326,
        [
            {"runs": [("Данные и инструменты", 34, True, C_FG_STRONG)], "space_after_px": 22},
            {
                "runs": [
                    (f"{facts['unique_addresses']} ", 72, True, C_ACCENT_TEXT),
                    ("адресов СПб и ЛО", 27, True, C_FG_STRONG),
                ],
                "space_after_px": 22,
            },
            {
                "line_spacing": 1.36,
                "runs": [("Актуальный каталог тарифов SkyNet, точный калькулятор цен и база заявок.", 23, False, C_FG)],
            },
        ],
    )

    # Bottom-Right: Architecture Choice (x=1092..1848, y=628..1028)
    add_bento(slide, 1092, 628, 756, 400, border_hex=C_ACCENT_BORDER, border_pt=1.0)
    add_text(slide, 1130, 662, 680, 44, [{"runs": [("Ваш выбор", 34, True, C_FG_STRONG)]}])

    add_tile(slide, 1130, 738, 304, 88, fill_hex=C_NEUTRAL_BG, border_hex=C_BORDER, radius_px=18)
    add_text(
        slide,
        1140,
        754,
        284,
        56,
        [{"align": PP_ALIGN.CENTER, "runs": [("LLM ведёт речь", 24, True, C_FG_STRONG)]}],
        valign=MSO_ANCHOR.MIDDLE,
    )

    add_text(
        slide,
        1438,
        754,
        64,
        56,
        [{"align": PP_ALIGN.CENTER, "runs": [("⇄", 30, True, C_ACCENT_BAR)]}],
        valign=MSO_ANCHOR.MIDDLE,
    )

    add_tile(slide, 1506, 738, 304, 88, fill_hex=C_ACCENT_BG, border_hex=C_ACCENT_BORDER, radius_px=18)
    add_text(
        slide,
        1516,
        754,
        284,
        56,
        [{"align": PP_ALIGN.CENTER, "runs": [("Код считает факты", 24, True, C_ACCENT_TEXT)]}],
        valign=MSO_ANCHOR.MIDDLE,
    )

    add_text(
        slide,
        1130,
        866,
        680,
        120,
        [
            {
                "line_spacing": 1.36,
                "runs": [("Модель общается с клиентом, а цены, акции и наличие дома проверяет только код.", 23, False, C_FG)],
            }
        ],
    )


def _build_slide_4(
    slide: Any,
    assets: dict[str, Any],
    facts: dict[str, Any],
    video_path: Path | None,
    poster_path: Path | None,
) -> None:
    logo_bytes, logo_aspect = assets["logo"]
    qr_bytes = assets["qr_bytes"]
    add_topbar(slide, logo_bytes, logo_aspect, "04 / 07")
    add_slide_title(slide, "Демонстрация прототипа")

    vx, vy, vw, vh = VIDEO_SLOT_PX
    # Soft crisp frame BEHIND video slot (zero overlap over movie shape!)
    add_bento(slide, vx - 6, vy - 6, vw + 12, vh + 12, border_hex=C_BORDER, radius_px=20)

    # Right Top QR Card (x=1412..1848, y=208..766)
    live_url = facts["live_site_url"]
    repo_url = f"https://{facts['github_url']}"
    qr_card = add_bento(slide, 1412, 208, 436, 558)
    qr_card.click_action.hyperlink.address = live_url
    add_text(
        slide,
        1440,
        238,
        380,
        44,
        [{"align": PP_ALIGN.CENTER, "runs": [("Попробуйте сейчас", 30, True, C_FG_STRONG)]}],
    )

    qr_frame = add_bento(slide, 1476, 304, 308, 308, border_hex=C_BORDER, radius_px=22, shadow=False)
    qr_frame.click_action.hyperlink.address = live_url
    qr_pic = slide.shapes.add_picture(io.BytesIO(qr_bytes), px(1494), px(322), width=px(272), height=px(272))
    qr_pic.click_action.hyperlink.address = live_url

    qr_caption_tb = add_text(
        slide,
        1440,
        630,
        380,
        118,
        [
            {
                "align": PP_ALIGN.CENTER,
                "line_spacing": 1.32,
                "space_after_px": 10,
                "runs": [
                    ("Наведите камеру и поговорите со ", 20, False, C_FG),
                    ("SkyNet Оператором", 20, True, C_FG_STRONG),
                ],
            },
            {
                "align": PP_ALIGN.CENTER,
                "runs": [(facts["live_site_host"], 17, True, C_ACCENT_TEXT)],
            },
        ],
    )
    qr_caption_tb.click_action.hyperlink.address = live_url

    # Right Bottom Dark Repo Card (x=1412..1848, y=788..946)
    repo_card = add_bento(slide, 1412, 788, 436, 158, dark=True)
    repo_card.click_action.hyperlink.address = repo_url
    repo_tb = add_text(
        slide,
        1442,
        814,
        376,
        110,
        [
            {"runs": [("Репозиторий проекта", 18, True, C_DARK_BLUE)], "space_after_px": 10},
            {"line_spacing": 1.32, "runs": [("github.com/sikw147852/\nhackathon-sky-net", 20, True, C_WHITE)]},
        ],
    )
    repo_tb.click_action.hyperlink.address = repo_url

    # Add embedded 1080p MP4 movie LAST so nothing sits above it and intercepts clicks
    if video_path is not None and video_path.is_file():
        movie = slide.shapes.add_movie(
            str(video_path),
            px(vx),
            px(vy),
            px(vw),
            px(vh),
            poster_frame_image=str(poster_path) if poster_path and poster_path.is_file() else None,
            mime_type="video/mp4",
        )
        _set_universal_video_timing(slide, movie.shape_id)


def _build_slide_5(slide: Any, assets: dict[str, Any], facts: dict[str, Any]) -> None:
    logo_bytes, logo_aspect = assets["logo"]
    add_topbar(slide, logo_bytes, logo_aspect, "05 / 07")
    add_slide_title(slide, "Что улучшили и как это проверили")

    # Top Left: Complex Case
    add_bento(slide, 72, 206, 876, 412)
    add_text(slide, 110, 238, 800, 44, [{"runs": [("Сложный случай", 34, True, C_FG_STRONG)]}])

    add_tile(slide, 110, 304, 800, 122, fill_hex=C_BUBBLE_CLIENT_BG, border_hex=C_BUBBLE_CLIENT_BORDER, radius_px=18)
    add_text(
        slide,
        136,
        322,
        748,
        88,
        [
            {
                "line_spacing": 1.36,
                "runs": [
                    ("Сначала «Парашютная, 18, корп. 1», затем поправка: ", 23, False, C_FG_STRONG),
                    ("«Переезжаю во второй корпус!»", 23, True, C_FG_STRONG),
                ],
            }
        ],
    )

    add_tile(slide, 110, 446, 800, 134, fill_hex=C_DANGER_BG, border_hex=C_DANGER_BORDER, radius_px=18)
    add_text(
        slide,
        136,
        466,
        748,
        96,
        [
            {
                "line_spacing": 1.36,
                "runs": [
                    ("До правок: ", 23, True, C_FG_STRONG),
                    ("агент не понял смену корпуса без повтора улицы и оформил заявку на старый 1-й корпус.", 23, False, C_FG_STRONG),
                ],
            }
        ],
    )

    # Top Right: Team Contribution
    add_bento(slide, 972, 206, 876, 412)
    add_text(slide, 1010, 238, 800, 44, [{"runs": [("Вклад команды", 34, True, C_FG_STRONG)]}])

    add_text(
        slide,
        1010,
        308,
        800,
        96,
        [
            {
                "line_spacing": 1.36,
                "runs": [("Научили распознавать устную смену корпуса и сразу сбрасывать старое подтверждение адреса.", 24, False, C_FG)],
            }
        ],
    )

    add_tile(slide, 1010, 426, 800, 154, fill_hex=C_SUCCESS_BG, border_hex=C_SUCCESS_BORDER, radius_px=18)
    add_text(
        slide,
        1036,
        448,
        748,
        110,
        [
            {
                "line_spacing": 1.36,
                "runs": [
                    ("SkyNet Оператор: ", 23, True, C_FG_STRONG),
                    ("«Адрес обновлён на корпус 2. По нему пока нет данных — оформлю запрос на проверку подключения.»", 23, False, C_FG_STRONG),
                ],
            }
        ],
    )

    # Bottom Section Heading + 3 Proof Cards
    add_text(slide, 72, 642, 600, 40, [{"runs": [("Проверка ответа", 30, True, C_FG_STRONG)]}])

    cards = [
        (True, "Итог по адресу", "Заказ → Проверка", "На непокрытый корпус не уходит ложная заявка", C_DARK_MUTED, C_DARK_BLUE, C_DARK_TEXT),
        (False, "Сценарная проверка", f"{facts['arena_passed']} из {facts['arena_total']}", "Диалогов без ошибок по адресам и ценам", C_FG_MUTED, C_ACCENT_TEXT, C_FG),
        (False, "Регрессия кода", f"{facts['pytest_passed']} тестов", "Кейс проверяется при каждом изменении", C_FG_MUTED, C_SUCCESS, C_FG),
    ]
    for i, (is_dark, label, num_txt, desc_txt, c_lbl, c_num, c_desc) in enumerate(cards):
        cx = 72 + i * 600
        add_bento(slide, cx, 694, 576, 334, dark=is_dark)
        add_text(
            slide,
            cx + 36,
            728,
            504,
            266,
            [
                {"runs": [(label, 19, True, c_lbl)], "space_after_px": 18},
                {"runs": [(num_txt, 50, True, c_num)], "space_after_px": 18},
                {"line_spacing": 1.34, "runs": [(desc_txt, 22, False, c_desc)]},
            ],
        )


def _build_slide_6(slide: Any, assets: dict[str, Any]) -> None:
    logo_bytes, logo_aspect = assets["logo"]
    add_topbar(slide, logo_bytes, logo_aspect, "06 / 07")
    add_slide_title(slide, "Что изменится для SkyNet")

    add_text(slide, 72, 206, 600, 40, [{"runs": [("Метрика", 30, True, C_FG_STRONG)]}])

    kpis = [
        ("↑ Конверсия\nв заявку", C_SUCCESS, "Клиент получает ответ 24/7 вместо брошенной формы на сайте."),
        ("↓ Время\nдо заявки", C_ACCENT_TEXT, "Подбор тарифа и сбор данных за 1–2 минуты разговора."),
        ("↓ Нагрузка\nна колл-центр", C_ACCENT_TEXT, "Типовые подключения и вопросы закрывает голосовой ИИ."),
    ]
    for i, (headline, c_head, desc) in enumerate(kpis):
        cx = 72 + i * 600
        add_bento(slide, cx, 258, 576, 316)
        add_text(
            slide,
            cx + 36,
            290,
            504,
            256,
            [
                {"line_spacing": 1.16, "space_after_px": 20, "runs": [(headline, 36, True, c_head)]},
                {"line_spacing": 1.36, "runs": [(desc, 23, False, C_FG)]},
            ],
        )

    # Bottom Left: Expected Effect
    add_bento(slide, 72, 598, 894, 430)
    add_text(
        slide,
        110,
        636,
        818,
        356,
        [
            {"runs": [("Ожидаемый эффект", 34, True, C_FG_STRONG)], "space_after_px": 26},
            {
                "line_spacing": 1.36,
                "space_after_px": 24,
                "runs": [
                    ("Клиент ", 25, True, C_FG_STRONG),
                    ("за 1–2 минуты понимает цену сейчас и после акции и сразу оформляет выбор.", 25, False, C_FG),
                ],
            },
            {
                "line_spacing": 1.36,
                "runs": [
                    ("SkyNet ", 25, True, C_FG_STRONG),
                    ("получает готовую заявку в CRM с адресом, тарифом, роутером и контактами.", 25, False, C_FG),
                ],
            },
        ],
    )

    # Bottom Right Dark Card: Pilot Check
    add_bento(slide, 990, 598, 858, 430, dark=True)
    add_text(
        slide,
        1028,
        636,
        782,
        356,
        [
            {"runs": [("Проверка в пилоте", 34, True, C_WHITE)], "space_after_px": 18},
            {"runs": [("1–2 недели", 64, True, C_DARK_BLUE)], "space_after_px": 18},
            {
                "line_spacing": 1.36,
                "space_after_px": 16,
                "runs": [
                    (
                        "Запуск на сайте или части звонков и сравнение с текущей формой заявок. "
                        "Нужен доступ к базе адресов и передаче заявок в CRM.",
                        23,
                        False,
                        C_DARK_TEXT,
                    )
                ],
            },
            {
                "line_spacing": 1.34,
                "runs": [
                    ("Ограничения демо: ", 21, True, C_DARK_GREEN),
                    (
                        "веб-сокет вместо SIP/АТС и учебная очередь SQLite — в пилоте подключаются SIP, API биллинга и CRM в РФ.",
                        21,
                        False,
                        C_DARK_MUTED,
                    ),
                ],
            },
        ],
    )


def _build_slide_7(slide: Any, assets: dict[str, Any], facts: dict[str, Any]) -> None:
    logo_bytes, logo_aspect = assets["logo"]
    orb_success = assets["orbs"]["success"]
    add_topbar(slide, logo_bytes, logo_aspect, "07 / 07")
    add_slide_title(slide, "Контакты команды")

    # Left Contact Card
    add_bento(slide, 72, 206, 992, 822)
    add_text(slide, 118, 260, 900, 74, [{"runs": [(facts["team_name"], 54, True, C_FG_STRONG)]}])

    tg = facts["representative_tg"]
    email = facts["representative_email"]
    gh = facts["github_url"]
    rows = [
        ("Представитель", facts["representative_name"], C_FG_STRONG, None, 25),
        ("Telegram", tg, C_ACCENT_TEXT, f"https://t.me/{tg.lstrip('@')}", 25),
        ("Почта", email, C_FG_STRONG, f"mailto:{email}", 25),
        ("GitHub", gh, C_FG_STRONG, f"https://{gh}", 21),
    ]
    for i, (k, v, c_val, href, val_px) in enumerate(rows):
        ry = 382 + i * 116
        row_tile = add_tile(slide, 118, ry, 900, 92, fill_hex=C_NEUTRAL_BG, border_hex=C_NEUTRAL_BORDER, radius_px=16)
        if href:
            row_tile.click_action.hyperlink.address = href
        add_text(slide, 146, ry + 24, 210, 44, [{"runs": [(k, 19, True, C_FG_MUTED)]}], valign=MSO_ANCHOR.MIDDLE)
        val_tb = add_text(
            slide,
            356,
            ry + 24,
            636,
            44,
            [{"runs": [(v, val_px, True, c_val)]}],
            valign=MSO_ANCHOR.MIDDLE,
        )
        if href:
            val_tb.click_action.hyperlink.address = href

    # Right Readiness Orb Card
    add_bento(slide, 1096, 206, 752, 822)
    add_pill(
        slide,
        1304,
        292,
        336,
        46,
        "✓ Готовы к вопросам жюри",
        fill_hex=C_SUCCESS_BG,
        border_hex=C_SUCCESS_BORDER,
        text_hex=C_SUCCESS,
        font_px=20,
    )

    slide.shapes.add_picture(io.BytesIO(orb_success), px(1324), px(392), width=px(296), height=px(296))

    add_text(
        slide,
        1160,
        742,
        624,
        150,
        [
            {"align": PP_ALIGN.CENTER, "space_after_px": 12, "runs": [("SkyNet Оператор", 38, True, C_FG_STRONG)]},
            {
                "align": PP_ALIGN.CENTER,
                "line_spacing": 1.32,
                "runs": [("Голосовой ИИ-консультант домашнего интернета", 24, False, C_FG)],
            },
        ],
    )


def assemble_pptx(
    assets: dict[str, Any],
    notes: list[str],
    facts: dict[str, Any],
    out_pptx: Path,
    video_path: Path | None = None,
    poster_path: Path | None = None,
) -> None:
    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W_IN)
    prs.slide_height = Inches(SLIDE_H_IN)
    blank_layout = prs.slide_layouts[6]

    backdrop_bytes: bytes = assets["backdrop"]
    slides: list[Any] = []
    for idx in range(7):
        slide = prs.slides.add_slide(blank_layout)
        # Single deduplicated ambient porcelain backdrop image; all cards & text remain 100% native vector
        slide.shapes.add_picture(
            io.BytesIO(backdrop_bytes),
            Inches(0),
            Inches(0),
            width=prs.slide_width,
            height=prs.slide_height,
        )
        slide.notes_slide.notes_text_frame.text = notes[idx]
        slides.append(slide)

    _build_slide_1(slides[0], assets, facts)
    _build_slide_2(slides[1], assets)
    _build_slide_3(slides[2], assets, facts)
    _build_slide_4(slides[3], assets, facts, video_path=video_path, poster_path=poster_path)
    _build_slide_5(slides[4], assets, facts)
    _build_slide_6(slides[5], assets)
    _build_slide_7(slides[6], assets, facts)

    out_pptx.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_pptx))


def export_libreoffice_odp(pptx_path: Path, odp_out: Path) -> Path | None:
    """Convert PPTX to native ODP using an isolated LibreOffice profile so macOS AVFoundation keeps .mp4 extension."""
    soffice_bin = SOFFICE_PATH if SOFFICE_PATH.is_file() else (Path(p) if (p := shutil.which("soffice")) else None)
    if soffice_bin is None:
        return None

    with tempfile.TemporaryDirectory(prefix="skynet_odp_") as td:
        tmp_dir = Path(td)
        subprocess.run(
            [
                str(soffice_bin),
                "-env:UserInstallation=file:///tmp/lo-headless-profile",
                "--headless",
                "--convert-to",
                "odp",
                "--outdir",
                str(tmp_dir),
                str(pptx_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        generated = tmp_dir / f"{pptx_path.stem}.odp"
        if not generated.is_file():
            raise RuntimeError(f"LibreOffice did not produce expected ODP at {generated}")
        odp_out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(generated, odp_out)
    return odp_out


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Claudex SkyNet Signal hybrid native-vector presentation.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT_PPTX, help="Output PPTX path")
    parser.add_argument("--odp-out", type=Path, default=DEFAULT_OUTPUT_ODP, help="Output native ODP path for LibreOffice macOS")
    parser.add_argument("--no-odp", action="store_true", help="Skip generating companion LibreOffice .odp file")
    parser.add_argument("--preview-dir", type=Path, default=None, help="Optional dir to save LibreOffice rendered slide PNGs")
    parser.add_argument("--video", type=Path, default=DEFAULT_VIDEO_PATH, help="MP4 video path to embed in Slide 4 16:9 slot")
    parser.add_argument("--no-video", action="store_true", help="Build deck without embedding video into Slide 4")
    parser.add_argument("--qr-out", type=Path, default=DEFAULT_QR_PNG_PATH, help="Output standalone PNG path for live site QR code")
    args = parser.parse_args()

    facts = load_facts()
    logo_bytes, logo_w, logo_h = extract_skynet_logo_png_bytes()
    qr_bytes = build_live_qr_png_bytes(facts["live_site_url"], out_png=args.qr_out)
    backdrop_png, orbs = render_graphic_assets()
    notes = build_speaker_notes(facts)

    assets = {
        "logo": (logo_bytes, logo_w / max(1, logo_h)),
        "qr_bytes": qr_bytes,
        "backdrop": backdrop_png,
        "orbs": orbs,
    }

    if args.no_video or not args.video or not args.video.is_file():
        assemble_pptx(assets, notes, facts, args.out, video_path=None, poster_path=None)
    else:
        with tempfile.TemporaryDirectory(prefix="skynet_ppt_vid_") as td:
            compat_mp4, poster_png, _dur_ms = prepare_ppt_video_and_poster(args.video, Path(td), poster_ts=22.0)
            assemble_pptx(assets, notes, facts, args.out, video_path=compat_mp4, poster_path=poster_png)

    size_mb = args.out.stat().st_size / (1024 * 1024)
    print(f"Built {args.out} (7 native vector slides, {size_mb:.2f} MiB)")

    if not args.no_odp and args.odp_out is not None:
        odp_path = export_libreoffice_odp(args.out, args.odp_out)
        if odp_path is not None:
            odp_mb = odp_path.stat().st_size / (1024 * 1024)
            print(f"Built {odp_path} (LibreOffice native ODP, {odp_mb:.2f} MiB)")

    print(f"QR saved to {args.qr_out} -> {facts['live_site_url']}")


if __name__ == "__main__":
    main()
