#!/usr/bin/env python3
"""Extract the 36 dog frames from the sprite sheet into assets/frames/.

Each cell is sliced from the 6x6 grid; the largest connected alpha-component
is kept (drops slivers bleeding over cell boundaries) and cropped to its own
content bbox. A manifest.json records each frame's cell-local bbox so the pet
can place frames exactly as they sit in the sheet (ground-aligned, centered).
"""
from PIL import Image, ImageDraw
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'assets' / 'dog.png'
OUT = ROOT / 'assets' / 'frames'
COLS, ROWS = 6, 6
ALPHA_MIN = 16

def largest_component_bbox(alpha_px, w, h):
    """BFS the alpha mask; return bbox of the biggest component (cell-local)."""
    seen = bytearray(w * h)
    best = None  # (area, minx, miny, maxx, maxy)
    for start in range(w * h):
        if seen[start] or alpha_px[start % w, start // w] < ALPHA_MIN:
            continue
        stack = [start]
        seen[start] = 1
        area = 0
        minx = miny = 10**9
        maxx = maxy = -1
        while stack:
            idx = stack.pop()
            x = idx % w
            y = idx // w
            area += 1
            if x < minx: minx = x
            if x > maxx: maxx = x
            if y < miny: miny = y
            if y > maxy: maxy = y
            for nx, ny in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                if 0 <= nx < w and 0 <= ny < h:
                    nidx = ny * w + nx
                    if not seen[nidx] and alpha_px[nx, ny] >= ALPHA_MIN:
                        seen[nidx] = 1
                        stack.append(nidx)
        if best is None or area > best[0]:
            best = (area, minx, miny, maxx, maxy)
    if best is None:
        return None
    _, minx, miny, maxx, maxy = best
    return (minx, miny, maxx + 1, maxy + 1)

def main():
    im = Image.open(SRC).convert('RGBA')
    W, H = im.size
    cellw = W / COLS
    cellh = H / ROWS
    manifest = {'cell_w': round(cellw), 'frames': {}}
    for r in range(ROWS):
        y0 = round(r * cellh); y1 = round((r + 1) * cellh)
        for c in range(COLS):
            x0 = round(c * cellw); x1 = round((c + 1) * cellw)
            cell = im.crop((x0, y0, x1, y1))
            w, h = cell.size
            alpha_px = cell.getchannel('A').load()
            bb = largest_component_bbox(alpha_px, w, h)
            if bb is None:
                print(f'WARN: empty cell r{r}c{c}', file=sys.stderr)
                bb = (0, 0, w, h)
            name = f'r{r}c{c}'
            manifest['frames'][name] = list(bb)
            cell.crop(bb).save(OUT / f'frame_{name}.png')
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / 'manifest.json', 'w') as f:
        json.dump(manifest, f, indent=1)
    print(f'wrote {len(manifest["frames"])} frames + manifest.json')
    # contact sheet on dark bg for visual checks
    boxes = manifest['frames']
    fw = max(bb[2] - bb[0] for bb in boxes.values())
    fh = max(bb[3] - bb[1] for bb in boxes.values())
    pad = 12
    sheet = Image.new('RGBA', (COLS * (fw + pad) + pad, ROWS * (fh + pad) + pad), (40, 44, 52, 255))
    d = ImageDraw.Draw(sheet)
    for r in range(ROWS):
        for c in range(COLS):
            name = f'r{r}c{c}'
            fr = Image.open(OUT / f'frame_{name}.png')
            x = pad + c * (fw + pad) + (fw - fr.width) // 2
            y = pad + r * (fh + pad) + (fh - fr.height) // 2
            sheet.alpha_composite(fr, (x, y))
            d.text((pad + c * (fw + pad), pad + r * (fh + pad) - 10), name, fill=(255, 200, 80, 255))
    sheet.save(ROOT / 'tools' / 'contact.png')

if __name__ == '__main__':
    main()
