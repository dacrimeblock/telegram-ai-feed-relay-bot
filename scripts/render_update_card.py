#!/usr/bin/env python3
"""Code-based social/update card renderer (no AI generation)."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps


CANVAS = (1200, 630)


def _pick_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates: Iterable[str] = (
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/SFNSMono.ttf",
        "/Library/Fonts/Courier New.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size, index=1 if bold else 0)
            except OSError:
                continue
    return ImageFont.load_default()


def _cover(image: Image.Image, size: tuple[int, int], centering: tuple[float, float]) -> Image.Image:
    return ImageOps.fit(image, size, method=Image.Resampling.LANCZOS, centering=centering)


def _soft_logo(logo: Image.Image, opacity: float) -> Image.Image:
    logo = logo.convert("RGBA")
    *rgb, a = logo.split()
    a = a.point(lambda p: int(p * opacity))
    return Image.merge("RGBA", (*rgb, a))


def _fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    bold: bool = False,
    min_size: int = 24,
) -> ImageFont.FreeTypeFont:
    for size in range(start_size, min_size - 1, -2):
        font = _pick_font(size, bold=bold)
        if draw.textlength(text, font=font) <= max_width:
            return font
    return _pick_font(min_size, bold=bold)


def _truncate_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    suffix = "..."
    clipped = text
    while clipped and draw.textlength(clipped + suffix, font=font) > max_width:
        clipped = clipped[:-1]
    return (clipped.rstrip() + suffix) if clipped else suffix


def build_card(
    bg_path: Path,
    logo_path: Path,
    output_path: Path,
    project_name: str,
    update_title: str,
    update_lines: list[str],
    tag: str,
) -> None:
    base = Image.open(bg_path).convert("RGB")
    logo_src = Image.open(logo_path).convert("RGBA")

    # GitHub-style minimal composition: flat base + very soft red ambience.
    blurred = _cover(base, CANVAS, centering=(0.58, 0.5)).filter(ImageFilter.GaussianBlur(15))
    blurred = ImageEnhance.Color(blurred).enhance(0.45)
    blurred = ImageEnhance.Brightness(blurred).enhance(0.34)
    flat = Image.new("RGB", CANVAS, (16, 18, 21))
    canvas = Image.blend(flat, blurred, 0.30).convert("RGBA")
    w, h = CANVAS

    shade = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shade)
    sdraw.rectangle((0, 0, int(w * 0.72), h), fill=(0, 0, 0, 78))
    canvas = Image.alpha_composite(canvas, shade)

    glow = Image.new("RGBA", CANVAS, (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.ellipse((865, -35, 1330, 430), fill=(188, 24, 34, 82))
    glow = glow.filter(ImageFilter.GaussianBlur(58))
    canvas = Image.alpha_composite(canvas, glow)

    draw = ImageDraw.Draw(canvas)
    content_left = 80
    content_width = 760

    font_meta = _pick_font(26)
    font_sub = _pick_font(23)
    font_line = _pick_font(24)
    font_footer = _pick_font(20)

    headline = f"{project_name.lower()}=={update_title}"
    font_headline = _fit_font(
        draw=draw,
        text=headline,
        max_width=content_width,
        start_size=72,
        bold=True,
        min_size=38,
    )

    draw.text((content_left, 88), f"New Release {project_name.lower()}", font=font_meta, fill=(184, 190, 198, 255))
    draw.text((content_left, 150), headline, font=font_headline, fill=(240, 243, 246, 255))
    draw.text((content_left, 255), "Changes since previous release", font=font_sub, fill=(151, 157, 165, 255))

    y = 314
    for line in update_lines[:4]:
        safe_line = _truncate_text(draw, line, font_line, content_width)
        draw.text((content_left, y), safe_line, font=font_line, fill=(210, 214, 220, 255))
        y += 48

    draw.text((content_left, 534), f"{tag}  //  1 maintainer", font=font_footer, fill=(164, 170, 178, 255))

    # Right icon card (small and quiet, no oversized watermark).
    card_box = (932, 84, 1120, 272)
    draw.rounded_rectangle(
        card_box,
        radius=24,
        fill=(11, 16, 27, 238),
        outline=(255, 255, 255, 26),
        width=2,
    )
    mark = _soft_logo(logo_src.resize((116, 116), Image.Resampling.LANCZOS), opacity=0.88)
    mark_x = card_box[0] + (card_box[2] - card_box[0] - mark.width) // 2
    mark_y = card_box[1] + (card_box[3] - card_box[1] - mark.height) // 2
    canvas.paste(mark, (mark_x, mark_y), mark)

    # Thin accent bar, echoing GitHub card footer strip.
    draw.rectangle((0, h - 10, w, h), fill=(165, 30, 40, 255))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(output_path, format="PNG", optimize=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render black-red update card using source background/logo.")
    parser.add_argument("--bg", required=True, type=Path, help="Background image path")
    parser.add_argument("--logo", required=True, type=Path, help="Logo image path")
    parser.add_argument("--out", required=True, type=Path, help="Output PNG path")
    parser.add_argument("--project", default="AI Feed Relay", help="Project name")
    parser.add_argument(
        "--title",
        default=datetime.now().strftime("%Y-%m-%d"),
        help="Update title/date text after UPDATE //",
    )
    parser.add_argument(
        "--line",
        action="append",
        default=[],
        help="Update line (repeat flag for multiple lines)",
    )
    parser.add_argument("--tag", default="@your_channel", help="Tag/footer text")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    lines = args.line or [
        "weekly digest pipeline stabilized",
        "wsj ai feed added to parser stack",
        "x thread fallback now policy-safe",
    ]
    build_card(
        bg_path=args.bg,
        logo_path=args.logo,
        output_path=args.out,
        project_name=args.project,
        update_title=args.title,
        update_lines=lines,
        tag=args.tag,
    )


if __name__ == "__main__":
    main()
