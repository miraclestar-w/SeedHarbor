"""Extract the selected marks from the user-provided 2752×1536 brand sheet.

Run with Pillow available:
    uv run --with pillow --no-project python scripts/build_brand_icons.py IMAGE
"""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw


def extract(source, box):
    mark = source.crop(box).convert("RGBA")
    # Remove only the connected outer backdrop; keep dark details in the mark.
    mask = mark.convert("L").point(lambda value: 0 if value < 115 else 255)
    ImageDraw.floodfill(mask, (0, 0), 128)
    alpha = mask.point(lambda value: 0 if value == 128 else 255)
    mark.putalpha(alpha)
    mark = mark.crop(alpha.getbbox())
    side = max(mark.size) + 4
    canvas = Image.new("RGBA", (side, side))
    canvas.paste(mark, ((side - mark.width) // 2, (side - mark.height) // 2))
    return canvas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    source = Image.open(args.image)
    if source.size != (2752, 1536):
        parser.error("Expected the original 2752×1536 brand sheet")
    destination = Path(__file__).resolve().parents[1] / "qbclean/static/brand"
    destination.mkdir(exist_ok=True)
    logo = extract(source, (1000, 390, 1750, 1142))
    small = extract(source, (2288, 990, 2480, 1183))
    for name, mark, size in [
        ("logo-128.png", logo, 128),
        ("apple-touch-icon.png", logo, 180),
        ("favicon-32.png", small, 32),
    ]:
        mark.resize((size, size), Image.Resampling.LANCZOS).save(destination / name, optimize=True)
    small.resize((64, 64), Image.Resampling.LANCZOS).save(
        destination / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)]
    )


if __name__ == "__main__":
    main()
