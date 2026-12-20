from PIL import Image, ImageFilter
import sys
im = Image.open('/home/mikael/Pet/assets/dog.png').convert('RGBA')
w, h = im.size
alpha = im.getchannel('A')
# measure bleed near vertical cell boundaries (6 cols)
cols, rows = 6, 6
cw, ch = w/cols, h/rows
px = alpha.load()
for r in range(rows):
    y0, y1 = int(r*ch), int((r+1)*ch)
    for b in range(1, cols):
        bx = int(b*cw)
        cnt = sum(1 for y in range(y0, y1) for x in range(bx-2, bx+2) if px[x, y] > 10)
        print(f'row {r} boundary x={bx}: opaque px within ±2: {cnt}', end='; ')
    print()
