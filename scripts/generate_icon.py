"""Generate a multi-resolution Ultron crimson energy-orb icon at assets/ultron.ico."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw


def generate_ultron_icon(output_path: Path, size: int = 256) -> Path:
    """Render a sleek multi-ring crimson/obsidian Ultron orb icon and save as ICO."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    cx = cy = size / 2.0

    # Obsidian circular backdrop
    backdrop_r = size * 0.46
    draw.ellipse(
        (cx - backdrop_r, cy - backdrop_r, cx + backdrop_r, cy + backdrop_r),
        fill=(12, 13, 18, 255),
        outline=(255, 42, 75, 220),
        width=max(2, size // 42),
    )

    # Soft crimson radial glow layers
    for step in range(28, 0, -1):
        frac = step / 28.0
        r = size * 0.36 * frac
        alpha = int(185 * (1.0 - frac) ** 1.4)
        red = 255
        green = int(42 + 80 * (1.0 - frac))
        blue = int(75 * (1.0 - frac * 0.4))
        draw.ellipse(
            (cx - r, cy - r, cx + r, cy + r),
            fill=(red, green, blue, alpha),
        )

    # Outer & inner plasma orbital rings
    for ring_frac, color, width_div in (
        (0.36, (255, 42, 75, 240), 48),
        (0.26, (255, 122, 51, 230), 56),
    ):
        rr = size * ring_frac
        draw.ellipse(
            (cx - rr, cy - rr, cx + rr, cy + rr),
            outline=color,
            width=max(2, size // width_div),
        )

    # Bright core spark
    core_r = size * 0.10
    draw.ellipse(
        (cx - core_r, cy - core_r, cx + core_r, cy + core_r),
        fill=(255, 215, 195, 255),
    )

    # Subtle diagonal orbital arc highlight
    arc_r = size * 0.41
    draw.arc(
        (cx - arc_r, cy - arc_r, cx + arc_r, cy + arc_r),
        start=-35,
        end=55,
        fill=(255, 122, 51, 200),
        width=max(2, size // 64),
    )
    draw.arc(
        (cx - arc_r, cy - arc_r, cx + arc_r, cy + arc_r),
        start=145,
        end=235,
        fill=(255, 42, 75, 200),
        width=max(2, size // 64),
    )

    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    img.save(str(output_path), format="ICO", sizes=sizes)
    return output_path


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    out = generate_ultron_icon(root / "assets" / "ultron.ico")
    print(f"Generated icon at {out}")
