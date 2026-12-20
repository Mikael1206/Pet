#!/usr/bin/env python3
"""Extract the 8-frame run cycle from the user's GIF into assets/frames/.

The GIF is a re-rendered cycle of the same dog (facing right), so it becomes
the 'run' clip directly. A run_manifest.json records each frame's bbox in GIF
coordinates so pet.py can place/flip/ground-align them like the sheet frames.
"""
from PIL import Image, ImageSequence
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parent.parent
SRC = Path('/home/mikael/Downloads/Animated Pixel Dog Running Cycle.gif')
OUT = ROOT / 'assets' / 'frames'

def main():
    gif = Image.open(SRC)
    frames = []
    durs = []
    for fr in ImageSequence.Iterator(gif):
        frames.append(fr.convert('RGBA'))
        durs.append(fr.info.get('duration', 120))
    manifest = {'ref_w': frames[0].width, 'ref_h': frames[0].height,
                'fps': round(1000.0 / max(durs), 2), 'frames': {}}
    for i, fr in enumerate(frames):
        bb = fr.getbbox()
        if bb is None:
            raise SystemExit(f'gif frame {i} is empty')
        name = f'rungif_{i}'
        manifest['frames'][name] = list(bb)
        fr.crop(bb).save(OUT / f'frame_{name}.png')
    with open(OUT / 'run_manifest.json', 'w') as f:
        json.dump(manifest, f, indent=1)
    print(f'wrote {len(frames)} run frames, fps={manifest["fps"]}')
    for n, bb in manifest['frames'].items():
        print(' ', n, bb, f'{bb[2]-bb[0]}x{bb[3]-bb[1]}')

if __name__ == '__main__':
    main()
