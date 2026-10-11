"""Permanent webs (weaving): strands the spider spins between surfaces, windows and page / app elements.

Weave: hold the weave button to shoot a strand (web_weave_speed 35 px/frame, max_weave_dist 1000: RECOVERED) at the
cursor. When it hits something, the strand runs from that point back to the spider; releasing the button fixes the
spider's end where the spider is (attached to what it stands on, or to the spot in mid-air). Each end is attached to
a collider (window, element, screen edge) by its key + offset, so a strand follows a dragged window or a scrolled
page, and snaps when its surface disappears.

Recovered rules used (sim/webbed_model.py, oWeb / reset_web_tracking): rest length and stretch = max(length / 20, 1);
jerk break (length change reversing with both changes > 4 px, oWeb_Step_2 L56-L59). DESKTOP placeholder: a strand
stretched beyond 3x its rest length snaps (the game's webs pull the attached objects together instead; desktop
windows are never moved by the app).
Strands flatter than 60 deg are one-way platforms the spider can walk on (web walking); every strand is a web anchor.
"""
import math

from desktop import colliders as C
import webbed_model as m

MAX_WEBS = 40
WALKABLE_DEG = 60.0
OVERSTRETCH = 3.0          # DESKTOP placeholder (see module doc)
SOURCE = 'webs'


class End:
    """A strand end: fixed point, or attached to a collider (key + offset from its origin)."""
    __slots__ = ('x', 'y', 'key', 'ox', 'oy')

    def __init__(self, x, y, key=None, world=None):
        self.x, self.y, self.key = x, y, None
        self.ox = self.oy = 0.0
        if key is not None and world is not None:
            c = world.get(key) if isinstance(key, tuple) else None
            if c is not None:
                gx, gy = c.origin()
                self.key, self.ox, self.oy = key, x - gx, y - gy

    def update(self, world):
        """False when the surface it hangs on is gone."""
        if self.key is None:
            return True
        c = world.get(self.key)
        if c is None:
            return False
        gx, gy = c.origin()
        self.x, self.y = gx + self.ox, gy + self.oy
        return True


class Web:
    _next = 1

    def __init__(self, a, b):
        self.id = Web._next
        Web._next += 1
        self.a, self.b = a, b
        self.length = max(1.0, self.current())                 # rest length
        self.stretch = m.web_stretch_for(self.length)           # RECOVERED (reset_web_tracking)
        self.buf = [self.length] * 3                            # length_buffer_1..3

    def current(self):
        return math.hypot(self.b.x - self.a.x, self.b.y - self.a.y)

    def step(self, world):
        """Follow the ends; returns a reason string when the strand snaps."""
        if not self.a.update(world) or not self.b.update(world):
            return 'surface gone'
        cl = self.current()
        self.buf = [cl, self.buf[0], self.buf[1]]
        if m.web_should_break(self.buf[0], self.buf[1], self.buf[2]):   # RECOVERED jerk rule
            return 'jerk'
        if cl > OVERSTRETCH * self.length:
            return 'overstretched'
        return None

    def colliders(self):
        a, b = (self.a, self.b) if self.a.x <= self.b.x else (self.b, self.a)
        ang = abs(math.degrees(math.atan2(b.y - a.y, b.x - a.x)))
        kind = 'platform' if ang <= WALKABLE_DEG else 'anchor'
        return [C.Collider(self.id, SOURCE, kind, (a.x, a.y, b.x, b.y), meta={'web': True})]


class Weaver:
    """Weave input state machine + the list of permanent webs."""
    def __init__(self):
        self.webs = []
        self.shot = None            # {'x','y','gh','gv','travelled'} while the weave shot flies
        self.hit = None             # End where the shot attached (strand pays out to the spider)
        self.was = False
        self.events = []            # ('made', web) / ('snap', web, reason) for sound / debug

    def step(self, sp, inp, world):
        pressed = inp.weave and not self.was
        released = self.was and not inp.weave
        self.was = inp.weave
        if pressed and self.shot is None and self.hit is None:
            sx, sy = sp.spinneret()
            d = m.point_direction(sx, sy, inp.aim[0], inp.aim[1])
            self.shot = {'x': sx, 'y': sy, 'gh': m.lengthdir_x(m.WEB_WEAVE_SPEED, d),
                         'gv': m.lengthdir_y(m.WEB_WEAVE_SPEED, d), 'travelled': 0.0}
            sp.shoot_anim = 10
        s = self.shot
        if s is not None:
            nx, ny = s['x'] + s['gh'], s['y'] + s['gv']
            hit = world.raycast(s['x'], s['y'], nx, ny)
            if hit:
                hx, hy, key = hit
                self.hit = End(hx, hy, key, world)
                self.shot = None
            else:
                s['x'], s['y'] = nx, ny
                s['travelled'] += m.WEB_WEAVE_SPEED
                if s['travelled'] > m.MAX_WEAVE_DIST:
                    self.shot = None
        if self.hit is not None and not self.hit.update(world):
            self.hit = None
        if released:
            if self.hit is not None:
                sx, sy = sp.spinneret()
                key = None
                if sp.grounded:                      # anchored under the feet, on whatever the spider stands on
                    sy = sp.y + 11
                    key = sp.ground_id if isinstance(sp.ground_id, tuple) else None
                web = Web(End(sx, sy, key, world), self.hit)
                if web.length >= 8:
                    self.webs.append(web)
                    self.events.append(('made', web))
                    if len(self.webs) > MAX_WEBS:
                        self.webs.pop(0)
            self.shot = None
            self.hit = None
        # existing strands follow their surfaces and may snap
        keep = []
        for w in self.webs:
            why = w.step(world)
            if why:
                self.events.append(('snap', w, why))
            else:
                keep.append(w)
        self.webs = keep
        world.set_source(SOURCE, [c for w in self.webs for c in w.colliders()])

    def strand(self, sp):
        """Line being woven right now: (x1, y1, x2, y2) or None."""
        sx, sy = sp.spinneret()
        if self.shot is not None:
            return sx, sy, self.shot['x'], self.shot['y']
        if self.hit is not None:
            return sx, sy, self.hit.x, self.hit.y
        return None

    def clear(self, world):
        self.webs = []
        world.set_source(SOURCE, [])
