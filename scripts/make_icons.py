#!/usr/bin/env python3
"""Generate crisp editorial square icons for PWA installation and Apple Podcasts RSS cover."""
from pathlib import Path
from PIL import Image, ImageDraw

ICONS_DIR = Path(__file__).resolve().parent.parent / "public" / "icons"
ICONS_DIR.mkdir(parents=True, exist_ok=True)


def draw_cover(size: int) -> Image.Image:
    # Editorial warm charcoal studio background with coral & teal broadcast rings
    img = Image.new("RGB", (size, size), (22, 24, 29))
    d = ImageDraw.Draw(img)
    cx, cy = size // 2, int(size * 0.48)

    # Outer rings
    for r_frac, color, width_frac in [
        (0.39, (52, 58, 69), 0.010),
        (0.31, (235, 102, 74), 0.014),
        (0.22, (74, 189, 172), 0.018),
    ]:
        r = int(size * r_frac)
        w = max(2, int(size * width_frac))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=w)

    # Center dual-host dots / radio core
    core = int(size * 0.095)
    d.ellipse([cx - core, cy - core, cx + core, cy + core], fill=(235, 102, 74))
    dot = int(size * 0.04)
    dx, dy = int(size * 0.24), int(size * 0.20)
    d.ellipse([cx + dx - dot, cy - dy - dot, cx + dx + dot, cy - dy + dot], fill=(74, 189, 172))
    d.ellipse([cx - dx - dot, cy + dy - dot, cx - dx + dot, cy + dy + dot], fill=(244, 184, 96))

    # Minimal soundbar equalizer strip at bottom
    bars = 9
    bar_w = max(3, int(size * 0.03))
    gap = max(3, int(size * 0.025))
    total_w = bars * bar_w + (bars - 1) * gap
    start_x = (size - total_w) // 2
    base_y = int(size * 0.87)
    heights = [0.04, 0.07, 0.11, 0.06, 0.13, 0.08, 0.10, 0.05, 0.03]
    for i, hf in enumerate(heights):
        bh = max(4, int(size * hf))
        x = start_x + i * (bar_w + gap)
        color = (235, 102, 74) if i % 2 == 0 else (74, 189, 172)
        d.rounded_rectangle([x, base_y - bh, x + bar_w, base_y], radius=bar_w // 2, fill=color)

    return img


def main():
    base = draw_cover(1400)
    base.save(ICONS_DIR / "cover.png", format="PNG", optimize=True)
    for sz, name in [(512, "icon-512.png"), (192, "icon-192.png"), (180, "apple-touch-icon.png")]:
        base.resize((sz, sz), Image.Resampling.LANCZOS).save(ICONS_DIR / name, format="PNG", optimize=True)
    print("Generated icons in", ICONS_DIR)


if __name__ == "__main__":
    main()
