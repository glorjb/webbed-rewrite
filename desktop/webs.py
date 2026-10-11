"""Permanent webs (weaving): elastic rope strands spun between two aimed points.

Weave (as in the game: a web between two places, not to the spider): press the weave button to shoot a strand at the
crosshair (point A, web_weave_speed 35 px/frame, max_weave_dist 1000: RECOVERED); while held, the strand runs from A
to the spider; on release a second shot flies to where the crosshair is then (point B) and the web is spun between A
and B. If the second shot finds nothing within reach, the web ends where the spider is.

Each end hangs on what it hit: on a page / app it is kept in that page's own coordinates (window or viewport origin
+ page position - scroll), so it survives scrolling and elements re-rendering, and lets go only when the page / window
itself disappears; on a window it follows the window; on a screen edge it is fixed.

Strands are taut elastic strings (DESKTOP approximation of the game's stretchy oWeb strands): the spider's weight bends
a strand into a dip under its feet, the dip springs and settles (a landing makes it bounce), and taut strands (ends
pulled apart) dip less. Recovered rules kept: rest length, stretch
max(length / 20, 1) and the jerk break (oWeb_Step_2 L56-L59). DESKTOP placeholder: a strand stretched beyond 3x its
rest length snaps.
"""
import math

from desktop import colliders as C
import webbed_model as m

MAX_WEBS = 40
WALKABLE_DEG = 60.0
OVERSTRETCH = 3.0
SOURCE = 'webs'
SAMPLES = 16               # shape points per strand
SAG = 1.0                  # px: resting sag of an unloaded strand
LOAD_SAG = 0.00035         # dip per (px/s^2 of load * px of chord): ~20 px under the spider on a 600 px strand
SPRING = 140.0             # 1/s^2: dip spring (bounce frequency)
DAMP = 7.0                 # 1/s: dip damping (settles in about a second)
KICK = 0.25                # share of a landing speed that plucks the strand
LOAD = 1.0                 # the spider's weight on a strand (x g)
H = 1.0 / 60.0


class End:
    """A strand / grapple end: fixed point, attached to a collider, or kept in its page's coordinates."""
    __slots__ = ('x', 'y', 'key', 'ox', 'oy', 'frame', 'fx', 'fy')

    def __init__(self, x, y, key=None, world=None):
        self.x, self.y, self.key, self.frame = x, y, None, None
        self.ox = self.oy = self.fx = self.fy = 0.0
        if key is None or world is None or not isinstance(key, tuple):
            return
        fr = world.frames.get(key[0])
        if fr is not None:                       # page / app: page coordinates (scroll-proof)
            self.frame = key[0]
            self.fx, self.fy = x - fr[0] + fr[2], y - fr[1] + fr[3]
            return
        c = world.get(key)
        if c is not None:
            gx, gy = c.origin()
            self.key, self.ox, self.oy = key, x - gx, y - gy

    def update(self, world):
        """False when what it hangs on is gone."""
        if self.frame is not None:
            fr = world.frames.get(self.frame)
            if fr is None:
                return False
            self.x, self.y = fr[0] + self.fx - fr[2], fr[1] + self.fy - fr[3]
            return True
        if self.key is None:
            return True
        c = world.get(self.key)
        if c is None:
            return False
        gx, gy = c.origin()
        self.x, self.y = gx + self.ox, gy + self.oy
        return True


class Web:
    """A taut elastic strand. Shape: the chord A-B bent at the spider's foot into a V (a taut string under a point
    load); the dip depth is a damped spring toward load * u * (1 - u) * chord / tension, so a landing spider makes the
    strand bounce and settle. Tension rises with stretch (recovered stretch = max(length / 20, 1)). DESKTOP model of
    the game's stretchy oWeb strands; rendering samples the shape into SAMPLES points."""
    _next = 1

    def __init__(self, a, b):
        self.id = Web._next
        Web._next += 1
        self.a, self.b = a, b
        self.length = max(1.0, math.hypot(b.x - a.x, b.y - a.y))             # rest length
        self.stretch = m.web_stretch_for(self.length)                          # RECOVERED (reset_web_tracking)
        self.buf = [self.length] * 3                                           # length_buffer_1..3
        self.u = 0.5                                                           # where the load / dip is (0..1)
        self.dip = 0.0                                                         # px, perpendicular, + = down
        self.dip_v = 0.0
        self.load = 0.0                                                        # px/s^2 equivalent this frame
        self.p = []
        self._shape()

    def chord(self):
        return math.hypot(self.b.x - self.a.x, self.b.y - self.a.y)

    def current(self):
        return sum(math.hypot(self.p[i + 1][0] - self.p[i][0], self.p[i + 1][1] - self.p[i][1])
                   for i in range(len(self.p) - 1))

    def load_at(self, x, y, amount):
        """The spider stands at (x, y): the dip moves under its feet."""
        ax, ay, bx, by = self.a.x, self.a.y, self.b.x, self.b.y
        ex, ey = bx - ax, by - ay
        L2 = ex * ex + ey * ey or 1.0
        self.u = max(0.05, min(0.95, ((x - ax) * ex + (y - ay) * ey) / L2))
        self.load += amount

    def kick(self, v):
        """Something landed on the strand with downward speed v (px/s): pluck it."""
        self.dip_v += v * KICK

    def _shape(self):
        ax, ay, bx, by = self.a.x, self.a.y, self.b.x, self.b.y
        ex, ey = bx - ax, by - ay
        L = math.hypot(ex, ey) or 1.0
        nx, ny = -ey / L, ex / L                     # perpendicular; make it point down (y grows downward)
        if ny < 0:
            nx, ny = -nx, -ny
        u = self.u
        self.p = []
        for k in range(SAMPLES + 1):
            t = k / SAMPLES
            f = t / u if t <= u else (1 - t) / (1 - u)                     # V shape under the load
            f = f * f * (3 - 2 * f)                                         # rounded (smoothstep) like a rope
            d = self.dip * f
            self.p.append([ax + ex * t + nx * d, ay + ey * t + ny * d])

    def step(self, world):
        """Follow the ends, spring the dip; returns a reason string when the strand snaps."""
        if not self.a.update(world) or not self.b.update(world):
            return 'surface gone'
        chord = self.chord()
        over = max(0.0, chord - self.length)
        tension = 1.0 + over / self.stretch                                 # taut strands dip less
        target = SAG + self.load * LOAD_SAG * self.u * (1 - self.u) * chord / tension
        self.dip_v += (SPRING * (target - self.dip) - DAMP * self.dip_v) * H
        self.dip += self.dip_v * H
        self.dip = max(-chord * 0.2, min(self.dip, chord * 0.45))
        self.load = 0.0
        self._shape()
        cl = self.current()
        self.buf = [cl, self.buf[0], self.buf[1]]
        if m.web_should_break(self.buf[0], self.buf[1], self.buf[2]):        # RECOVERED jerk rule
            return 'jerk'
        if chord > OVERSTRETCH * self.length:
            return 'overstretched'
        return None

    def tension(self):
        """Recovered oWeb tension magnitude for the strand's current length (N)."""
        return m.web_tension_magnitude(self.current(), self.length, self.stretch)

    def colliders(self):
        out = []
        for i in range(len(self.p) - 1):
            (ax, ay), (bx, by) = self.p[i], self.p[i + 1]
            if ax > bx:
                ax, ay, bx, by = bx, by, ax, ay
            ang = abs(math.degrees(math.atan2(by - ay, bx - ax)))
            kind = 'platform' if ang <= WALKABLE_DEG else 'anchor'
            out.append(C.Collider('%d.%d' % (self.id, i), SOURCE, kind, (ax, ay, bx, by), meta={'web': self.id}))
        return out


class Weaver:
    """Two-point weave input + the permanent webs."""
    def __init__(self):
        self.webs = []
        self.shot = None            # {'x','y','gh','gv','travelled','stage'} while a weave shot flies (stage 'a'/'b')
        self.a = None               # End of the first point while the button is held
        self.was = False
        self.events = []            # ('made', web) / ('snap', web, reason)

    def _fire(self, sp, aim, stage):
        sx, sy = sp.spinneret()
        d = m.point_direction(sx, sy, aim[0], aim[1])
        self.shot = {'x': sx, 'y': sy, 'gh': m.lengthdir_x(m.WEB_WEAVE_SPEED, d),
                     'gv': m.lengthdir_y(m.WEB_WEAVE_SPEED, d), 'travelled': 0.0, 'stage': stage}
        sp.shoot_anim = 10

    def _make(self, a, b):
        web = Web(a, b)
        if web.length >= 8:
            self.webs.append(web)
            self.events.append(('made', web))
            if len(self.webs) > MAX_WEBS:
                self.webs.pop(0)

    def step(self, sp, inp, world):
        pressed = inp.weave and not self.was
        released = self.was and not inp.weave
        self.was = inp.weave
        if pressed and self.shot is None and self.a is None:
            self._fire(sp, inp.aim, 'a')
        if released:
            if self.a is not None and self.shot is None:
                self._fire(sp, inp.aim, 'b')                 # second point: where the crosshair is now
            elif self.shot is not None and self.shot['stage'] == 'a':
                self.shot = None                             # released before the first point was reached
        s = self.shot
        if s is not None:
            nx, ny = s['x'] + s['gh'], s['y'] + s['gv']
            hit = world.raycast(s['x'], s['y'], nx, ny)
            if hit:
                end = End(hit[0], hit[1], hit[2], world)
                if s['stage'] == 'a':
                    self.a = end
                elif self.a is not None:
                    self._make(self.a, end)
                    self.a = None
                self.shot = None
            else:
                s['x'], s['y'] = nx, ny
                s['travelled'] += m.WEB_WEAVE_SPEED
                if s['travelled'] > m.MAX_WEAVE_DIST:
                    if s['stage'] == 'b' and self.a is not None:     # nothing in reach: end at the spider
                        self._make(self.a, self._spider_end(sp, world))
                        self.a = None
                    self.shot = None
        if self.a is not None and not self.a.update(world):
            self.a = None
        # the spider's weight on the strand it stands on
        if sp.grounded and isinstance(sp.ground_id, tuple) and sp.ground_id[0] == SOURCE:
            wid = int(str(sp.ground_id[1]).split('.')[0])
            for w in self.webs:
                if w.id == wid:
                    w.load_at(sp.x, sp.y + 11, LOAD * m.GRAVITY_MPS2[1] / m.M_PER_PX)
                    if sp.land_speed > 0:
                        w.kick(sp.land_speed)
        keep = []
        for w in self.webs:
            why = w.step(world)
            if why:
                self.events.append(('snap', w, why))
            else:
                keep.append(w)
        self.webs = keep
        world.set_source(SOURCE, [c for w in self.webs for c in w.colliders()])

    def _spider_end(self, sp, world):
        sx, sy = sp.spinneret()
        if sp.grounded:
            return End(sx, sp.y + 11, sp.ground_id if isinstance(sp.ground_id, tuple) else None, world)
        return End(sx, sy)

    def strand(self, sp):
        """Lines being woven right now: [(x1, y1, x2, y2)]."""
        sx, sy = sp.spinneret()
        out = []
        if self.a is not None:
            out.append((self.a.x, self.a.y, sx, sy))
        if self.shot is not None:
            out.append((sx, sy, self.shot['x'], self.shot['y']))
        return out

    def clear(self, world):
        self.webs = []
        self.a = None
        self.shot = None
        world.set_source(SOURCE, [])
