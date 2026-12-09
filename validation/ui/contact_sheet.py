"""Tile screenshots from one or two galleries into review sheets.

    # one gallery: several states per sheet
    python -m validation.ui.contact_sheet --a temp_runs/ui/shots/baseline/desktop-dark

    # two galleries: old | new, state by state
    python -m validation.ui.contact_sheet --a .../baseline/desktop-dark --b .../next/desktop-dark

Tall pages are cropped to `--max-height` source pixels so a 12000 px page does
not shrink every other tile to a thumbnail.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw

LABEL_HEIGHT = 26
GAP = 14
BACKGROUND = (24, 24, 28)
LABEL_COLOR = (235, 235, 240)


def _tile(path: Path, width: int, max_height: int) -> Image.Image:
    image = Image.open(path).convert("RGB")
    if image.height > max_height:
        image = image.crop((0, 0, image.width, max_height))
    scale = width / image.width
    return image.resize((width, max(1, round(image.height * scale))), Image.LANCZOS)


def _labelled(tile: Image.Image, label: str) -> Image.Image:
    canvas = Image.new("RGB", (tile.width, tile.height + LABEL_HEIGHT), BACKGROUND)
    ImageDraw.Draw(canvas).text((4, 6), label, fill=LABEL_COLOR)
    canvas.paste(tile, (0, LABEL_HEIGHT))
    return canvas


def _row(tiles: list[Image.Image]) -> Image.Image:
    width = sum(t.width for t in tiles) + GAP * (len(tiles) - 1)
    height = max(t.height for t in tiles)
    row = Image.new("RGB", (width, height), BACKGROUND)
    x = 0
    for tile in tiles:
        row.paste(tile, (x, 0))
        x += tile.width + GAP
    return row


def build(dir_a: Path, dir_b: Path | None, out_dir: Path, tile_width: int, max_height: int, per_sheet: int, names: list[str]) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    shots = sorted(p for p in dir_a.glob("*.png") if not names or any(n in p.name for n in names))
    rows: list[Image.Image] = []
    for shot in shots:
        tiles = [_labelled(_tile(shot, tile_width, max_height), f"{dir_a.parent.name}/{dir_a.name}/{shot.stem}")]
        if dir_b is not None and (dir_b / shot.name).is_file():
            tiles.append(_labelled(_tile(dir_b / shot.name, tile_width, max_height), f"{dir_b.parent.name}/{dir_b.name}/{shot.stem}"))
        rows.append(_row(tiles))
    sheets: list[Path] = []
    columns = 1 if dir_b is not None else per_sheet
    group = 1 if dir_b is not None else per_sheet
    for index in range(0, len(rows), group):
        chunk = rows[index:index + group]
        sheet = _row(chunk) if columns > 1 else chunk[0]
        path = out_dir / f"sheet-{index // group + 1:02d}.png"
        sheet.save(path)
        sheets.append(path)
    return sheets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--a", type=Path, required=True, help="gallery directory (one viewport-theme folder)")
    parser.add_argument("--b", type=Path, help="second gallery to place beside the first")
    parser.add_argument("--out", type=Path, help="output directory (default: <a>/../_sheets/<a-name>)")
    parser.add_argument("--tile-width", type=int, default=700)
    parser.add_argument("--max-height", type=int, default=2200)
    parser.add_argument("--per-sheet", type=int, default=2)
    parser.add_argument("--names", default="", help="comma-separated name fragments to include")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    out_dir = args.out or args.a.parent / "_sheets" / args.a.name
    names = [n.strip() for n in args.names.split(",") if n.strip()]
    for path in build(args.a, args.b, out_dir, args.tile_width, args.max_height, args.per_sheet, names):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
