#!/usr/bin/env python3
"""Charcoal - a pixel dog that lives on your Linux desktop (Cinnamon/X11).

GTK3 transparent always-on-top window. Behaviours:
  - owns the bottom of the screen: wanders, sprints around her territory,
    sits, naps (Zzz), rolls, looks around
  - touching her with the cursor makes her happy for a moment (no chasing)
  - grab & drag anywhere, drops with gravity
Right-click menu: size / Quit.
"""
import os
import sys
import json
import math
import random
import fcntl
import subprocess

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib
import cairo

ROOT = os.path.dirname(os.path.abspath(__file__))
FRAMES_DIR = os.path.join(ROOT, 'assets', 'frames')
TICK_MS = 40
DT = TICK_MS / 1000.0

# reference: the idle sit pose (r0c0) is 152px tall in the sheet
REF_HEIGHT = 152.0
SIZES = {'S': 76.0, 'M': 100.0, 'L': 140.0}   # exact sit-height in px

# run cycle comes from the reference GIF; scale it so her running stance
# keeps the sheet's proportion (sheet run pose is ~122px vs 152px sit)
RUN_HEIGHT_RATIO = 0.80

# clip -> (frames, fps).  walk natively faces LEFT in the artwork;
# the GIF run cycle natively faces RIGHT.
CLIPS = {
    'idle':  (['r0c0', 'r0c1', 'r0c2', 'r0c5'], 3),
    'sleep': (['r0c3', 'r0c4'], 2),
    'walk':  (['r4c0', 'r4c1', 'r4c2', 'r4c3', 'r4c4', 'r4c5'], 10),
    'run':   ([f'rungif_{i}' for i in range(8)], 8.33),
    'sniff': (['r2c0', 'r2c1'], 3),
    'roll':  (['r2c2', 'r2c3', 'r2c4', 'r2c5'], 7),
    'turn':  (['r1c0', 'r1c1'], 4),
    'alert': (['r3c4', 'r3c5'], 4),
    'happy': (['r1c2', 'r0c2'], 5),
    'held':  (['r1c3'], 2),
}
FACING = {
    'idle': 'front', 'sleep': 'front', 'roll': 'front',
    'turn': 'front', 'happy': 'front', 'sniff': 'front',
    'walk': 'left', 'held': 'right', 'alert': 'right', 'run': 'right',
}
# Cinnamon's panel window renders above even keep-above windows and extends a
# few px above its visual edge; stand clearly above it so feet never clip
DOCK_MARGIN = 12


class Pet:
    def __init__(self):
        self.size_key = 'S'
        self.target = SIZES[self.size_key]
        self.state = 'IDLE'
        self.state_timer = random.uniform(1.2, 3.0)
        self.anim_t = 0.0
        self.clip = 'idle'
        self.facing = 1            # 1 = native, -1 = mirrored
        self.pos = (100.0, 100.0)  # ground point (bottom-center), root coords
        self.vy = 0.0
        self.grab_offset = (0, 0)
        self.touch_cd = 0.0

        self.manifest = json.load(open(os.path.join(FRAMES_DIR, 'manifest.json')))
        self.cell_w = self.manifest['cell_w']
        self.bboxes = self.manifest['frames']
        self.run_manifest = json.load(open(os.path.join(FRAMES_DIR, 'run_manifest.json')))
        # which clip each frame belongs to (for its scale factor)
        self.frame_clip = {}
        for clip, (names, _fps) in CLIPS.items():
            for n in names:
                self.frame_clip[n] = clip

        self.build_ui()
        self.build_frames()
        screen = self.win.get_screen()
        self.geom = screen.get_monitor_geometry(
            screen.get_monitor_at_point(*self.pointer()))
        self.load_workarea()
        self.pos = (self.work[0] + self.work[2] - 160, self.ground())
        self.update_input_shape()
        self.place_window()
        self.win.show_all()
        GLib.timeout_add(TICK_MS, self.tick)

    # ---------- ui ----------
    def build_ui(self):
        self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.win.set_decorated(False)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        self.win.set_keep_above(True)
        self.win.set_accept_focus(False)
        self.win.set_focus_on_map(False)
        self.win.set_resizable(False)
        self.win.set_app_paintable(True)
        self.win.set_title('Charcoal')
        screen = self.win.get_screen()
        visual = screen.get_rgba_visual()
        if visual:
            self.win.set_visual(visual)
        self.area = Gtk.DrawingArea()
        self.win.add(self.area)

        self.area.connect('draw', self.on_draw)
        self.win.connect('button-press-event', self.on_press)
        self.win.connect('button-release-event', self.on_release)
        self.win.connect('realize', self.on_realized)

        self.menu = self.build_menu()

    def on_realized(self, *_a):
        self.update_input_shape()

    def build_menu(self):
        menu = Gtk.Menu()
        size_item = Gtk.MenuItem(label='Size')
        size_menu = Gtk.Menu()
        prev = None
        for key in ('S', 'M', 'L'):
            item = Gtk.RadioMenuItem(label=f'{key}  ({int(SIZES[key])}px sit)', group=prev)
            prev = item
            if key == self.size_key:
                item.set_active(True)
            item.connect('activate', self.on_size, key)
            size_menu.append(item)
        size_item.set_submenu(size_menu)
        menu.append(size_item)

        menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label='Quit')
        quit_item.connect('activate', self.on_quit)
        menu.append(quit_item)
        menu.show_all()
        return menu

    # ---------- frames ----------
    def build_frames(self):
        """Pre-scale every frame; place it exactly as it sits in its source.

        One exact uniform scale per size for all sheet frames (sit pose =
        exactly SIZES[key] px tall). The GIF run cycle is scaled to keep the
        sheet's run/sit stance proportion.
        """
        self.frames = {}
        self.max_half = 0.0
        self.max_top = 0.0

        s = self.target / REF_HEIGHT
        row_ground = {}
        for name, bb in self.bboxes.items():
            r = int(name[1])
            row_ground[r] = max(row_ground.get(r, 0), bb[3])
        for name, bb in self.bboxes.items():
            clip = self.frame_clip.get(name)
            if clip is None:
                continue
            minx, miny, maxx, maxy = bb
            self._add_frame(name, s, minx, miny, maxx, maxy,
                            center_x=self.cell_w / 2.0,
                            ground=row_ground[int(name[1])])

        gm = self.run_manifest
        gframes = gm['frames']
        run_ref_h = max(bb[3] - bb[1] for bb in gframes.values())
        f_run = self.target * RUN_HEIGHT_RATIO / run_ref_h
        gif_ground = max(bb[3] for bb in gframes.values())
        for name, bb in gframes.items():
            minx, miny, maxx, maxy = bb
            self._add_frame(name, f_run, minx, miny, maxx, maxy,
                            center_x=gm['ref_w'] / 2.0, ground=gif_ground)

        self.win_w = int(math.ceil(self.max_half * 2)) + 2
        self.win_h = int(math.ceil(self.max_top)) + 1
        self.area.set_size_request(self.win_w, self.win_h)

    def _add_frame(self, name, f, minx, miny, maxx, maxy, center_x, ground):
        w = max(1, int(round((maxx - minx) * f)))
        h = max(1, int(round((maxy - miny) * f)))
        cx = (minx + maxx) / 2.0
        x_off = (cx - center_x) * f              # offset of content centre
        y_off = (ground - maxy) * f              # lift above source ground
        pb = GdkPixbuf.Pixbuf.new_from_file(os.path.join(FRAMES_DIR, f'frame_{name}.png'))
        normal = pb.scale_simple(w, h, GdkPixbuf.InterpType.NEAREST)
        flip = pb.flip(horizontal=True).scale_simple(w, h, GdkPixbuf.InterpType.NEAREST)
        self.frames[name] = (normal, flip, w, h, x_off, y_off)
        self.max_half = max(self.max_half, abs(x_off) + w / 2.0)
        self.max_top = max(self.max_top, h + y_off)

    def set_scale(self, key):
        self.size_key = key
        self.target = SIZES[key]
        self.build_frames()
        self.update_input_shape()
        self.place_window()

    # ---------- helpers ----------
    def load_workarea(self):
        """Usable desktop area (excludes Cinnamon panels/docks)."""
        gx, gy, gw, gh = self.geom.x, self.geom.y, self.geom.width, self.geom.height
        self.work = (gx, gy, gw, gh)
        try:
            out = subprocess.run(
                ['xprop', '-root', '_NET_WORKAREA'],
                capture_output=True, text=True, timeout=3).stdout
            parts = [int(p) for p in out.split('=')[-1].split(',') if p.strip().isdigit()]
            if len(parts) >= 4:
                wx, wy, ww, wh = parts[:4]
                x0, y0 = max(wx, gx), max(wy, gy)
                x1, y1 = min(wx + ww, gx + gw), min(wy + wh, gy + gh)
                if x1 > x0 and y1 > y0:
                    self.work = (x0, y0, x1 - x0, y1 - y0)
        except Exception:
            pass  # keep full monitor as fallback

    def ground(self):
        return self.work[1] + self.work[3] - DOCK_MARGIN

    def clamp(self, x, y):
        wx, wy, ww, wh = self.work
        x = max(wx + self.win_w / 2 - 10, min(x, wx + ww - self.win_w / 2 + 10))
        y = max(wy + self.win_h, min(y, wy + wh - DOCK_MARGIN))
        return x, y

    def place_window(self):
        x, y = self.pos
        self.win.move(int(x - self.win_w / 2), int(y - self.win_h))

    def current_frame(self):
        names, fps = CLIPS[self.clip]
        idx = int(self.anim_t * fps) % len(names)
        return self.frames[names[idx]]

    def drawn_rect(self):
        """Content rect of the current frame within the window (root coords)."""
        _normal, _flip, w, h, x_off, y_off = self.current_frame()
        dx = (self.win_w - w) / 2.0 + (-x_off if self.facing == -1 else x_off)
        dy = self.win_h - h - y_off
        x, y = self.pos
        return (x - self.win_w / 2 + dx, y - self.win_h + dy, w, h)

    def set_clip(self, clip, facing=None):
        if facing is not None:
            self.facing = facing
        if self.clip != clip:
            self.clip = clip
            self.anim_t = 0.0
            self.update_input_shape()
            self.place_window()

    def face_towards(self, dx):
        """Face the direction of movement (artwork natively faces left/right)."""
        if abs(dx) < 2:
            return
        native = FACING[self.clip]
        if native == 'front':
            return
        moving_right = dx > 0
        if native == 'left':
            self.facing = -1 if moving_right else 1
        else:  # 'right'
            self.facing = 1 if moving_right else -1

    def face_move(self):
        """Face the horizontal wander/sprint direction."""
        native = FACING[self.clip]
        if native == 'front':
            return
        if native == 'left':
            self.facing = 1 if self.wander_dir < 0 else -1
        else:  # 'right'
            self.facing = -1 if self.wander_dir < 0 else 1

    def update_input_shape(self):
        gdk_win = self.win.get_window()
        if gdk_win is None:
            return
        x, y, w, h = self.drawn_rect()
        lx = x - (self.pos[0] - self.win_w / 2)
        ly = y - (self.pos[1] - self.win_h)
        region = cairo.Region(cairo.RectangleInt(int(lx), int(ly), int(w), int(h)))
        gdk_win.input_shape_combine_region(region, 0, 0)

    def pointer(self):
        dev = Gdk.Display.get_default().get_default_seat().get_pointer()
        _screen, px, py = dev.get_position()
        return px, py

    def touched(self, px, py):
        x, y, w, h = self.drawn_rect()
        return x - 5 <= px <= x + w + 5 and y - 5 <= py <= y + h + 5

    # ---------- events ----------
    def on_draw(self, _widget, cr):
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
        cr.set_operator(cairo.Operator.SOURCE)
        cr.paint()
        cr.set_operator(cairo.Operator.OVER)
        normal, flip, w, h, x_off, y_off = self.current_frame()
        pb = flip if self.facing == -1 else normal
        dx = (self.win_w - w) / 2.0 + (-x_off if self.facing == -1 else x_off)
        dy = self.win_h - h - y_off
        Gdk.cairo_set_source_pixbuf(cr, pb, dx, dy)
        cr.paint()
        return False

    def on_press(self, _widget, event):
        if event.button == 3:
            self.menu.popup_at_pointer(event)
            return True
        if event.button == 1:
            px, py = self.pointer()
            self.grab_offset = (px - self.pos[0], py - self.pos[1])
            self.state = 'DRAG'
            self.set_clip('held')
            return True
        return False

    def on_release(self, _widget, event):
        if event.button == 1 and self.state == 'DRAG':
            self.state = 'FALL'
            self.vy = 60.0 * self.target / 100.0
            self.set_clip('held')
            return True
        return False

    def on_size(self, item, key):
        if item.get_active():
            self.set_scale(key)

    def on_quit(self, _item):
        Gtk.main_quit()

    # ---------- brain ----------
    # weighted action pool; the same action is never picked twice in a row
    ACTIONS = (
        ('WANDER', 22), ('SPRINT', 20), ('NAP', 14), ('SNIFF', 14),
        ('ROLL', 10), ('TURN', 10), ('ALERT', 10),
    )

    def pick_idle_action(self):
        choices = [(st, w) for st, w in self.ACTIONS
                   if st != getattr(self, 'last_action', None)]
        total = sum(w for _s, w in choices)
        pick = random.uniform(0, total)
        for st, w in choices:
            pick -= w
            if pick <= 0:
                break
        self.last_action = st
        if st == 'WANDER':
            self.state = 'WANDER'
            self.state_timer = random.uniform(1.0, 4.0)
            self.wander_dir = random.choice((-1, 1))
            self.wander_speed = random.uniform(0.7, 1.1) * self.target
        elif st == 'SPRINT':
            self.state = 'SPRINT'
            self.state_timer = random.uniform(0.7, 2.6)
            self.wander_dir = random.choice((-1, 1))
            self.sprint_speed = random.uniform(3.8, 5.6) * self.target
        elif st == 'NAP':
            self.state = 'NAP'
            self.state_timer = random.uniform(2.0, 9.0)
            self.set_clip('sleep')
        elif st == 'SNIFF':
            self.state = 'SNIFF'
            self.state_timer = random.uniform(1.5, 3.0)
            self.set_clip('sniff')
        elif st == 'ROLL':
            self.state = 'ROLL'
            self.state_timer = random.uniform(0.8, 1.1)
            self.set_clip('roll')
        elif st == 'TURN':
            self.state = 'TURN'
            self.state_timer = random.uniform(1.0, 1.6)
            self.set_clip('turn')
        else:
            self.state = 'ALERT'
            self.state_timer = random.uniform(1.2, 2.2)
            px, _py = self.pointer()
            self.face_towards(px - self.pos[0])
            self.set_clip('alert')

    def slide(self, dx):
        """Move horizontally, return True if we bumped the screen edge."""
        x, y = self.pos
        x += dx
        cx, _cy = self.clamp(x, y)
        self.pos = (cx, y)
        self.place_window()
        return abs(cx - x) > 0.5

    def tick(self):
        try:
            self.update()
        except Exception:
            import traceback
            traceback.print_exc()
            Gtk.main_quit()
            return False
        return True

    def update(self):
        px, py = self.pointer()
        touch = self.touched(px, py)
        self.anim_t += DT
        self.tick_n = getattr(self, 'tick_n', 0) + 1
        if self.tick_n % 25 == 0:
            self.dbg(f'ptr=({px},{py}) touch={touch}')

        s = self.state

        # a touch of the cursor just makes her happy for a moment; she
        # never follows the cursor around
        if self.touch_cd > 0:
            self.touch_cd -= DT
        if s != 'DRAG' and touch and self.touch_cd <= 0:
            self.state = 'HAPPY'
            s = 'HAPPY'
            self.state_timer = 0.9
            self.face_towards(px - self.pos[0])
            self.set_clip('happy')

        if s == 'IDLE':
            self.set_clip('idle')
            self.state_timer -= DT
            if self.state_timer <= 0:
                self.pick_idle_action()

        elif s == 'WANDER':
            self.set_clip('walk')
            self.face_move()
            bumped = self.slide(self.wander_dir * self.wander_speed * DT)
            self.state_timer -= DT
            if self.state_timer <= 0 or bumped:
                if random.random() < 0.25 and not bumped:
                    # pause and sniff this spot before moving on
                    self.state = 'SNIFF'
                    self.state_timer = random.uniform(1.0, 2.2)
                    self.set_clip('sniff')
                else:
                    self.state = 'IDLE'
                    self.state_timer = random.uniform(1.0, 3.0)

        elif s == 'SPRINT':
            self.set_clip('run')
            self.face_move()
            bumped = self.slide(self.wander_dir * self.sprint_speed * DT)
            self.state_timer -= DT
            if self.state_timer <= 0 or bumped:
                if random.random() < 0.35 and not bumped:
                    # whip around and dash back
                    self.wander_dir *= -1
                    self.sprint_speed *= random.uniform(0.8, 1.2)
                    self.state_timer = random.uniform(0.6, 1.8)
                else:
                    self.state = 'IDLE'
                    self.state_timer = random.uniform(1.0, 3.0)

        elif s == 'NAP':
            self.set_clip('sleep')
            self.state_timer -= DT
            if self.state_timer <= 0:
                self.state = 'IDLE'
                self.state_timer = random.uniform(1.2, 3.0)

        elif s in ('ROLL', 'TURN', 'ALERT', 'HAPPY', 'SNIFF'):
            self.state_timer -= DT
            if self.state_timer <= 0:
                if s == 'HAPPY':
                    self.touch_cd = 1.5
                self.state = 'IDLE'
                self.state_timer = random.uniform(1.2, 3.0)

        elif s == 'DRAG':
            x = px - self.grab_offset[0]
            y = py - self.grab_offset[1]
            self.pos = self.clamp(x, y)
            self.place_window()

        elif s == 'FALL':
            g = 1500.0 * self.target / 100.0
            self.vy += g * DT
            x, y = self.pos
            y += self.vy * DT
            if y >= self.ground():
                self.pos = self.clamp(x, self.ground())
                self.place_window()
                self.state = 'IDLE'
                self.state_timer = random.uniform(1.2, 3.0)
                self.set_clip('idle')
            else:
                self.pos = self.clamp(x, y)
                self.place_window()
                self.set_clip('held')

        self.win.queue_draw()

    def dbg(self, msg):
        if os.environ.get('CHARCOAL_DEBUG'):
            print(f'[{__import__("time").monotonic():.1f}] {self.state} {self.clip} '
                  f'facing={self.facing} '
                  f'pos=({self.pos[0]:.0f},{self.pos[1]:.0f}) {msg}', flush=True)


def main():
    # single instance
    lock_path = os.path.join(GLib.get_user_runtime_dir() if GLib.get_user_runtime_dir() else '/tmp',
                             'charcoal-pet.lock')
    lock = open(lock_path, 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print('Charcoal is already running.', file=sys.stderr)
        return 0

    pet = Pet()
    Gtk.main()
    return 0


if __name__ == '__main__':
    sys.exit(main())
