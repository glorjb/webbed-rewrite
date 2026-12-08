"""Web network (weaving), modelled on the game's own webs: straight strands (oWeb) between nodes (oWebNode).

Game model (recovered, sim/webbed_model.py / P1 doc):
  * a strand is a straight line between two nodes; it pulls its ends together with
    F = web_pull_power * min(1, (current_length - length) / stretch)  (0 below 0.1 N), stretch = max(length / 20, 1)
  * a node is either attached to something (a surface: here a window, page / app element or screen edge) or a free
    physics body (oWebNode: radius 2 px, density 2, linear damping 2) where strands meet;
  * a strand snaps on the jerk rule (length change reversing with both changes > 4 px, oWeb_Step_2 L56-L59);
  * web walking: the spider puts half its weight into the strand, split between its two ends by position
    (oPlayer_Step_0 L1159-L1169).
Weaving between two aimed points (A, then B on release). When A or B hits a strand, the strand is split at a new free
junction node, so webs connect and pull on each other; a new strand that crosses existing strands is joined to them
at the crossings. When a web is attached onto another web, short connector strands branch from the junction to the
nearest other strands (APPROX: the game's exact connector rule is not decoded).
Ends on pages / apps are kept in the page's coordinates (World.frames), so they scroll with the page.
"""
import math

from desktop import colliders as C
import webbed_model as m

SOURCE = 'webs'
MAX_STRANDS = 160
WALKABLE_DEG = 60.0
OVERSTRETCH = 3.0          # DESKTOP placeholder: windows are never pulled, so a strand pulled beyond 3x snaps
H = 1.0 / 60.0
SUBSTEPS = 4
NODE_R_M = 2 * m.M_PER_PX                                      # oWebNode radius 2 px
NODE_MASS = m.WEB_NODE['density'] * math.pi * NODE_R_M ** 2    # Box2D mass of the node circle (kg)
NODE_DAMPING = m.WEB_NODE['lin_damping']                       # Box2D linear damping 2.0
PULL = m.WEB_PULL_POWER                                        # 1 N
CONNECT_RADIUS = 45.0      # APPROX: connector strands reach strands this close to a new junction (game px)
CONNECTORS = 2             # APPROX: at most this many connectors per junction
MIN_STRAND = 4.0
GRAPPLE_HOLD = 0.8         # DESKTOP: a grappled web node is pulled with at most 80 % of what its strands can hold
PRETENSION = 0.90          # DESKTOP: rest length / spanned distance of a new strand: webs are spun taut
TAUT_GAIN = 4.0            # DESKTOP (user choice): tension keeps rising with stretch (stiff spring, no 1 N cap), so
                           # webs and cobwebs stay tense under load instead of sagging into deep Vs as the game's
                           # capped formula would
MASS_SPIDER = m.player_mass_kg()
MIN_ROPE = 16.0            # shortest swing rope (px)
REEL_SPD = 3.0             # px/step: W / S shorten / lengthen the swing rope (DESKTOP)
FADE_TIME = 120            # oWeb fade_time (oWeb_Create_0 L35): frames a loose web takes to fade away
MIN_PIECE = 20.0           # split_web keeps a cut piece only if its current length is >= 20 px (asm 0x4cbcef)
COMPLEX_WEBS = 20          # oWeb_Draw_0 L19: at most 20 webs a frame are drawn as wobbling ropes
STEP_PLUCK = 0.025         # draw_spider: a foot landing on a web: slack_v = 0.025 * random_sign()
DIP_MAX = 8.0              # DESKTOP: the dip a load presses into a strand is at most this (px) ...
DIP_MAX_FRAC = 0.06        # ... and at most this fraction of the strand's length (webs react, not too much)
DIP_K = 0.3                # DESKTOP: spring toward the loaded shape (per frame) ...
DIP_DAMP = 0.75            # ... and its damping: a small bounce on landing, then it settles
DIP_OVERSHOOT = 1.25       # a bounce may swing at most this far past the cap


class End:
    """Where a node hangs: fixed point, attached to a collider, or kept in its page's coordinates."""
    __slots__ = ('x', 'y', 'key', 'ox', 'oy', 'frame', 'fx', 'fy')

    def __init__(self, x, y, key=None, world=None):
        self.x, self.y, self.key, self.frame = x, y, None, None
        self.ox = self.oy = self.fx = self.fy = 0.0
        if key is None or world is None or not isinstance(key, tuple):
            return
        fr = world.frames.get(key[0])
        if fr is not None:                       # page / app: page coordinates (moves exactly with the scroll)
            self.frame = key[0]
            self.fx, self.fy = x - fr[0] + fr[2], y - fr[1] + fr[3]
            return
        c = world.get(key)
        if c is not None:
            gx, gy = c.origin()
            self.key, self.ox, self.oy = key, x - gx, y - gy

    def update(self, world):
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


class Node:
    _next = 1

    def __init__(self, x, y, end=None):
        self.id = Node._next
        Node._next += 1
        self.x, self.y = x, y
        self.vx = self.vy = 0.0
        self.fx = self.fy = 0.0          # accumulated force this substep (N)
        self.fx_ext = self.fy_ext = 0.0  # external force this frame (grapple pull)
        self.end = end                   # End when attached to a surface, None when free (physics body)
        self.alive = True
        self.wrap = None                 # (obstacle key, corner index) when the node is a strand bent round a corner

    def update(self, world):
        """Grapple-anchor interface: True while the node exists."""
        return self.alive


class Strand:
    _next = 1

    def __init__(self, a, b, length=None):
        self.id = Strand._next
        Strand._next += 1
        self.a, self.b = a, b
        # rest length; a new strand is spun slightly taut (PRETENSION, APPROX) so webs look straight as in the game
        self.length = max(1.0, length if length is not None else self.current() * PRETENSION)
        self.stretch = m.web_stretch_for(self.length)                              # RECOVERED
        self.buf = [self.current()] * 3
        self.fade = 0                    # frames left of fading out (oWeb alarm[1]); 0 = anchored
        self.slack = 0.0                 # vibration (oWeb_Step_0 L54-L68): drawn as a wobble, plays the note
        self.slack_v = 0.0
        self.avg_slack_v = -1.0
        self.pluck = False               # pluck_string: set by a foot / jump, taken by the web's next update
        self.note_due = False            # start a new note now (after this frame's slack update)
        self.note = None                 # the aTwang voice (desktop/audio.py)
        self.dip = 0.0                   # sideways bend (px, along perp()) where a load presses on the strand
        self.dip_v = 0.0
        self.dip_t = 0.5                 # where along the strand (0..1) the bend is
        self.loads = []                  # [(t, fx, fy)] point loads this frame (N): the spider's weight, a grapple

    def current(self):
        return math.hypot(self.b.x - self.a.x, self.b.y - self.a.y)

    def tension(self):
        """Strand tension (N). The game caps it at web_pull_power (web_tension_magnitude); here it keeps rising
        with stretch (TAUT_GAIN) so webs stay tense."""
        over = (self.current() - self.length) / self.stretch
        f = PULL * TAUT_GAIN * over
        return f if f > 0.1 else 0.0

    def unit(self):
        L = self.current() or 1e-9
        return (self.b.x - self.a.x) / L, (self.b.y - self.a.y) / L

    def perp(self):
        """Unit normal (-uy, ux)."""
        ux, uy = self.unit()
        return -uy, ux

    def point(self, t):
        """Point at t along the strand as it is drawn: straight, plus the dip (a kink at dip_t) where it is loaded."""
        x, y = self.a.x + (self.b.x - self.a.x) * t, self.a.y + (self.b.y - self.a.y) * t
        if self.dip:
            dt = min(max(self.dip_t, 1e-6), 1 - 1e-6)
            w = t / dt if t <= dt else (1 - t) / (1 - dt)
            px, py = self.perp()
            x += px * self.dip * w
            y += py * self.dip * w
        return x, y

    def proj(self, x, y):
        """t (0..1) of the point of the straight strand closest to (x, y)."""
        return self.closest(x, y)[1]

    def closest(self, x, y):
        """(distance, t along the strand, point) of the closest point to (x, y)."""
        ax, ay, bx, by = self.a.x, self.a.y, self.b.x, self.b.y
        ex, ey = bx - ax, by - ay
        L2 = ex * ex + ey * ey or 1e-9
        t = max(0.0, min(1.0, ((x - ax) * ex + (y - ay) * ey) / L2))
        px, py = ax + ex * t, ay + ey * t
        return math.hypot(px - x, py - y), t, (px, py)


def _inside(r, x, y, pad=1.5):
    return r[0] - pad <= x <= r[2] + pad and r[1] - pad <= y <= r[3] + pad


def _seg_hits_rect(x1, y1, x2, y2, r, shrink=1.0):
    """Does the segment pass through the inside of rectangle r (shrunk by `shrink`)?"""
    l, t, rr, b = r[0] + shrink, r[1] + shrink, r[2] - shrink, r[3] - shrink
    if l >= rr or t >= b:
        return False
    t0, t1 = 0.0, 1.0
    dx, dy = x2 - x1, y2 - y1
    for p, d, lo, hi in ((x1, dx, l, rr), (y1, dy, t, b)):
        if abs(d) < 1e-12:
            if p <= lo or p >= hi:
                return False
            continue
        a, c = (lo - p) / d, (hi - p) / d
        if a > c:
            a, c = c, a
        t0, t1 = max(t0, a), min(t1, c)
        if t0 >= t1:
            return False
    return True


def _wrap_corner(x1, y1, x2, y2, r):
    """(index, (x, y)) of the corner of r the strand bends round: the corner farthest from the cut line on the
    side with fewer corners (the short way round), nudged 1 px outward."""
    corners = [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]
    ex, ey = x2 - x1, y2 - y1
    side = [(cx - x1) * ey - (cy - y1) * ex for cx, cy in corners]
    pos = [i for i, v in enumerate(side) if v > 0]
    neg = [i for i, v in enumerate(side) if v <= 0]
    group = pos if 0 < len(pos) <= len(neg) or not neg else neg
    i = max(group, key=lambda k: abs(side[k]))
    cx, cy = corners[i]
    ox = -1.0 if i in (0, 3) else 1.0
    oy = -1.0 if i in (0, 1) else 1.0
    return i, (cx + ox, cy + oy)


def _cross(p1, p2, p3, p4):
    """Intersection parameters (t on p1p2, u on p3p4) of two segments, or None."""
    d = (p2[0] - p1[0]) * (p4[1] - p3[1]) - (p2[1] - p1[1]) * (p4[0] - p3[0])
    if abs(d) < 1e-9:
        return None
    t = ((p3[0] - p1[0]) * (p4[1] - p3[1]) - (p3[1] - p1[1]) * (p4[0] - p3[0])) / d
    u = ((p3[0] - p1[0]) * (p2[1] - p1[1]) - (p3[1] - p1[1]) * (p2[0] - p1[0])) / d
    return (t, u) if 0.02 < t < 0.98 and 0.02 < u < 0.98 else None


def rope_points(x1, y1, x2, y2, slack, step=2.0):
    """gml_Script_draw_rope: a wave across the line, amplitude min(len / 5, 32) * slack under a parabola envelope,
    wavelength 64 + 128 * (1 - slack). APPROX: the vertex spacing (`step`) is not decoded."""
    d = math.hypot(x2 - x1, y2 - y1)
    if d < 1e-6:
        return [(x1, y1), (x2, y2)]
    amp = min(d / 5.0, 32.0)
    k = d / (64.0 + (1.0 - slack) * 128.0) * math.pi
    ux, uy = (x2 - x1) / d, (y2 - y1) / d
    nx, ny = uy, -ux                                         # point_direction + 90 (screen y down)
    n = max(2, int(d / step))
    pts = []
    for i in range(n + 1):
        r = i / n                                            # fraction along the line from the first end
        off = (1 - 4 * (r - 0.5) ** 2) * amp * math.sin(-r * k) * slack
        pts.append((x1 + ux * d * r + nx * off, y1 + uy * d * r + ny * off))
    return pts


class StrandPoint:
    """A point at a fraction t along a strand: where a grapple holds a web (no node, no mass). Follows the strand as
    it moves and bends; when the strand is split or cut, moves to whichever strand now runs through that point."""

    def __init__(self, weaver, strand, t):
        self.weaver, self.strand, self.t = weaver, strand, t
        self.x, self.y = strand.point(t)
        self.key = (SOURCE, 's%d' % strand.id)

    def update(self, world):
        s = self.strand
        if s not in self.weaver.strands or s.fade:
            best = None
            for c in self.weaver.strands:
                if c.fade:
                    continue
                d, t, _ = c.closest(self.x, self.y)
                if d <= 4.0 and 0.0 < t < 1.0 and (best is None or d < best[0]):
                    best = (d, c, t)
            if best is None:
                return False                                 # cut away: let go
            _, self.strand, self.t = best
            self.key = (SOURCE, 's%d' % self.strand.id)
        self.x, self.y = self.strand.point(self.t)
        return True


class Weaver:
    """Two-point weave input + the web network (nodes and strands)."""
    def __init__(self):
        self.nodes = []
        self.strands = []
        self.shot = None            # {'x','y','gh','gv','travelled','stage'} while a weave shot flies
        self.a = None               # Node of the first point while the button is held
        self._a_on_web = False
        self.rope = None            # length (px) of the strand the spider hangs on while weaving (swinging)
        self.was = False
        self.events = []            # ('made', strand) / ('snap', strand, reason)

    # ------------------------------------------------------------------ network edits
    def strand_by_key(self, key):
        if not (isinstance(key, tuple) and key[0] == SOURCE):
            return None
        try:
            sid = int(str(key[1]).lstrip('s'))
        except ValueError:
            return None
        return next((s for s in self.strands if s.id == sid), None)

    def split(self, s, t):
        """Split strand s at t (0..1) with a new free junction node; returns the node."""
        x, y = s.a.x + (s.b.x - s.a.x) * t, s.a.y + (s.b.y - s.a.y) * t
        j = Node(x, y)
        self.nodes.append(j)
        self.strands.remove(s)
        self.strands += [Strand(s.a, j, s.length * t), Strand(j, s.b, s.length * (1 - t))]
        return j

    def cut(self, s, u):
        """split_web: cut strand s at u (0..1). Each side at least MIN_PIECE long stays, ending in a new loose node at
        the cut (it then fades and swings). Returns the new loose nodes."""
        px, py = s.a.x + (s.b.x - s.a.x) * u, s.a.y + (s.b.y - s.a.y) * u
        cl = s.current()
        self.strands.remove(s)
        self.events.append(('cut', s, (px, py)))
        loose = []
        if cl * u >= MIN_PIECE:
            n = Node(px, py)
            self.strands.append(Strand(s.a, n, s.length * u))
            loose.append(n)
        if cl * (1 - u) >= MIN_PIECE:
            n = Node(px, py)
            self.strands.append(Strand(n, s.b, s.length * (1 - u)))
            loose.append(n)
        self.nodes += loose
        return loose

    def cut_segment(self, x0, y0, x1, y1):
        """Cut every anchored strand the segment crosses (oBullet_Step_0 L4-L18). Returns the new loose nodes."""
        loose = []
        for s in list(self.strands):
            if s.fade or s not in self.strands:
                continue
            hit = _cross((x0, y0), (x1, y1), (s.a.x, s.a.y), (s.b.x, s.b.y))
            if hit:
                loose += self.cut(s, hit[1])
        return loose

    def node_at_hit(self, hx, hy, key, world):
        """A node where a shot hit: a junction on a strand, or a node attached to the surface."""
        s = self.strand_by_key(key)
        if s is not None:
            d, t, _ = s.closest(hx, hy)
            if t <= 0.02:
                return s.a, True
            if t >= 0.98:
                return s.b, True
            return self.split(s, t), True
        n = Node(hx, hy, End(hx, hy, key, world))
        self.nodes.append(n)
        return n, False

    def connect(self, a, b):
        """New strand a-b, joined to every strand it crosses."""
        if a is b or math.hypot(b.x - a.x, b.y - a.y) < MIN_STRAND:
            return None
        pts = []
        for s in list(self.strands):
            if s.a in (a, b) or s.b in (a, b):
                continue
            hit = _cross((a.x, a.y), (b.x, b.y), (s.a.x, s.a.y), (s.b.x, s.b.y))
            if hit:
                pts.append((hit[0], s, hit[1]))
        chain = [a]
        for t, s, u in sorted(pts, key=lambda q: q[0]):
            if s in self.strands:
                chain.append(self.split(s, u))
        chain.append(b)
        made = None
        for p, q in zip(chain, chain[1:]):
            made = Strand(p, q)
            self.strands.append(made)
        self.events.append(('made', made))
        while len(self.strands) > MAX_STRANDS:
            self.strands.pop(0)
        return made

    def sprout(self, j, exclude):
        """APPROX: short connector strands from a junction to the nearest other strands (like the game's extra
        threads when a web is attached onto a web)."""
        cands = []
        for s in self.strands:
            if s.a is j or s.b is j or s in exclude:
                continue
            d, t, (px, py) = s.closest(j.x, j.y)
            if 6.0 < d <= CONNECT_RADIUS and 0.05 < t < 0.95:
                cands.append((d, s, t))
        for d, s, t in sorted(cands, key=lambda q: q[0])[:CONNECTORS]:
            if s in self.strands:
                k = self.split(s, t)
                self.connect(j, k)

    # ------------------------------------------------------------------ input
    def _fire(self, sp, aim, stage):
        sx, sy = sp.spinneret()
        d = m.point_direction(sx, sy, aim[0], aim[1])
        self.shot = {'x': sx, 'y': sy, 'gh': m.lengthdir_x(m.WEB_WEAVE_SPEED, d),
                     'gv': m.lengthdir_y(m.WEB_WEAVE_SPEED, d), 'travelled': 0.0, 'stage': stage}
        sp.shoot_anim = 10
        sp.fired = True

    def _finish(self, b, b_on_web):
        a = self.a
        self.a = None
        self.connect(a, b)

    def step(self, sp, inp, world):
        pressed = inp.weave and not self.was
        released = self.was and not inp.weave
        self.was = inp.weave
        if pressed and self.shot is None and self.a is None:
            self._fire(sp, inp.aim, 'a')
        if released:
            if self.a is not None and self.shot is None:
                self._fire(sp, inp.aim, 'b')
            elif self.shot is not None and self.shot['stage'] == 'a':
                self.shot = None
        s = self.shot
        if s is not None:
            nx, ny = s['x'] + s['gh'], s['y'] + s['gv']
            own = (sp.riding.key,) if getattr(sp, 'riding', None) is not None else ()
            hit = world.raycast(s['x'], s['y'], nx, ny, skip=own)
            if hit:
                node, on_web = self.node_at_hit(hit[0], hit[1], hit[2], world)
                if on_web:                                   # attached onto a web: connector threads branch out
                    self.sprout(node, set())
                if s['stage'] == 'a':
                    self.a, self._a_on_web = node, on_web
                    self.rope = max(MIN_ROPE, math.hypot(sp.x - node.x, sp.y - node.y))
                elif self.a is not None:
                    self._finish(node, on_web)
                    sp.cling_cd = max(getattr(sp, 'cling_cd', 0), 20)   # don't grab the strand just spun
                self.shot = None
            else:
                s['x'], s['y'] = nx, ny
                s['travelled'] += m.WEB_WEAVE_SPEED
                if s['travelled'] > m.MAX_WEAVE_DIST:
                    if s['stage'] == 'b' and self.a is not None:
                        self._finish(self._spider_node(sp, world), False)
                        sp.cling_cd = max(getattr(sp, 'cling_cd', 0), 20)
                    self.shot = None
        if self.a is not None and not self.a.alive:
            self.a = None
        if self.a is None or not inp.weave:
            self.rope = None
        self.simulate(sp, world)
        world.set_source(SOURCE, self.colliders())

    def _spider_node(self, sp, world):
        sx, sy = sp.spinneret()
        if sp.grounded:
            n = Node(sx, sp.y + 11, End(sx, sp.y + 11, sp.ground_id if isinstance(sp.ground_id, tuple) else None,
                                         world))
        else:
            n = Node(sx, sy, End(sx, sy))
        self.nodes.append(n)
        return n

    # ------------------------------------------------------------------ physics
    def simulate(self, sp, world):
        for n in self.nodes:                                 # attached nodes follow their surface
            if n.end is not None and not n.end.update(world):
                n.end = None                                 # surface gone: the node hangs free
            if n.end is not None:
                n.x, n.y = n.end.x, n.end.y
        load = None                                          # the spider's half weight on the strand it walks
        for st in self.strands:
            st.loads = []
        key = sp.cling if getattr(sp, 'cling', None) else None
        if isinstance(key, tuple) and key[0] == SOURCE:
            st = self.strand_by_key(key)
            if st is not None:
                t = getattr(sp, 'web_t', None)
                if t is None:
                    t = st.proj(sp.x, sp.y)
                w = 0.5 * MASS_SPIDER * m.GRAVITY_MPS2[1]       # oPlayer_Step_0 L1159-L1169
                load = ((st.a, w * (1 - t)), (st.b, w * t))
                st.loads.append((t, 0.0, w))
        anchor = getattr(sp, 'anchor_end', None)
        if isinstance(anchor, Node) and sp.forces.get('grapple'):
            gx, gy = sp.forces['grapple']                    # the grapple pulls the web node toward the spider
            k = sum(1 for st in self.strands if anchor in (st.a, st.b))
            cap = GRAPPLE_HOLD * k * PULL                     # DESKTOP: the web bends and holds instead of tearing
            f = math.hypot(gx, gy)
            scale = min(1.0, cap / f) if f > 1e-9 else 0.0
            anchor.fx_ext, anchor.fy_ext = -gx * scale, -gy * scale
        elif isinstance(anchor, StrandPoint) and sp.forces.get('grapple') and anchor.strand in self.strands:
            gx, gy = sp.forces['grapple']                    # a grapple on a strand pulls its two ends (by t)
            st, t = anchor.strand, anchor.t
            cap = GRAPPLE_HOLD * 2 * PULL
            f = math.hypot(gx, gy)
            scale = min(1.0, cap / f) if f > 1e-9 else 0.0
            fx, fy = -gx * scale, -gy * scale
            st.a.fx_ext += fx * (1 - t)
            st.a.fy_ext += fy * (1 - t)
            st.b.fx_ext += fx * t
            st.b.fy_ext += fy * t
            st.loads.append((t, fx, fy))
        h = H / SUBSTEPS
        for _ in range(SUBSTEPS):
            for n in self.nodes:
                n.fx = n.fx_ext
                n.fy = n.fy_ext + NODE_MASS * m.GRAVITY_MPS2[1]
            if load:
                for n, f in load:
                    n.fy += f
            for s in self.strands:
                cl = s.current()
                t = s.tension()
                if t <= 0 or cl < 1e-6:
                    continue
                ux, uy = (s.b.x - s.a.x) / cl, (s.b.y - s.a.y) / cl
                if not s.fade or s.a.end is None:          # a fading web pulls only loose nodes (oWeb_Step_0 L29)
                    s.a.fx += t * ux
                    s.a.fy += t * uy
                if not s.fade or s.b.end is None:
                    s.b.fx -= t * ux
                    s.b.fy -= t * uy
            damp = 1.0 / (1.0 + h * NODE_DAMPING)            # Box2D linear damping
            for n in self.nodes:
                if n.end is not None:
                    n.vx = n.vy = 0.0
                    continue
                n.vx = (n.vx + n.fx / NODE_MASS / m.M_PER_PX * h) * damp
                n.vy = (n.vy + n.fy / NODE_MASS / m.M_PER_PX * h) * damp
                n.x += n.vx * h
                n.y += n.vy * h
        world.web_pull = {}                                  # window id -> (fx, fy) N: webs pull windows
        for n in self.nodes:
            n.fx_ext = n.fy_ext = 0.0
            wid = None
            if n.end is not None and n.end.key is not None and n.end.key[0] == 'windows':
                wid = str(n.end.key[1]).split('.')[0]
            elif n.end is not None and n.end.frame and n.end.frame.startswith('uia:'):
                wid = n.end.frame.split(':')[1]                  # a web on an app's element pulls that window
            elif n.end is not None and n.end.key is not None and n.end.key[0] == 'board':
                wid = 'board:%s' % str(n.end.key[1]).split('.')[0]   # webs pull skateboards too
            if wid is not None:
                f = world.web_pull.get(wid, (0.0, 0.0))
                world.web_pull[wid] = (f[0] + n.fx, f[1] + n.fy - NODE_MASS * m.GRAVITY_MPS2[1])
        self.wrap_corners(world)
        self.update_fading()
        self.update_slack()
        self.update_dips()
        keep = []
        for s in self.strands:
            cl = s.current()
            s.buf = [cl, s.buf[0], s.buf[1]]
            if s.fade:
                keep.append(s)
                continue
            why = 'jerk' if m.web_should_break(s.buf[0], s.buf[1], s.buf[2]) else \
                'overstretched' if cl > OVERSTRETCH * s.length + 20 else None
            if why:
                self.events.append(('snap', s, why))
            else:
                keep.append(s)
        self.strands = keep
        used = {id(s.a) for s in self.strands} | {id(s.b) for s in self.strands}
        for n in self.nodes:
            if id(n) not in used and n is not self.a:
                n.alive = False
        self.nodes = [n for n in self.nodes if n.alive]
        for n in self.nodes:                                 # free nodes stay inside the room
            if n.end is None and not world.inside_room(n.x, n.y):
                w = world.work_of(n.x, n.y)
                n.x, n.y = min(max(n.x, w[0]), w[2]), min(max(n.y, w[1]), w[3])
                n.vx = n.vy = 0.0

    def update_slack(self):
        """oWeb_Step_0 L54-L68: each anchored web's slack is a damped spring, k = clamp(4 / stretch, 0, 1)."""
        for s in self.strands:
            s.note_due, s.pluck = s.pluck, False             # the note starts after the slack update (L82)
            if s.fade:                                       # not anchored: slack_v = 0 and slack settles (L72-L73)
                s.slack_v = 0.0
                s.slack *= 0.95                              # APPROX: the exact settling step is not decoded
                continue
            k = min(max(4.0 / s.stretch, 0.0), 1.0)
            s.slack_v = min(max(s.slack_v, -1.0), 1.0)
            s.slack_v += -k * s.slack
            s.slack = min(max(s.slack + s.slack_v, -1.0), 1.0)
            s.avg_slack_v = s.slack_v if s.avg_slack_v == -1 else s.avg_slack_v + (s.slack_v - s.avg_slack_v) * 0.5
            s.slack_v *= 0.95
            s.slack *= 0.95
            if abs(s.slack_v) < 0.01 and abs(s.slack) < 0.01:
                s.slack_v = 0.0
                s.slack = 0.0                                # APPROX: stop drawing a sub-pixel wobble

    def update_dips(self):
        """DESKTOP: a point load F at t bends a taut strand of tension T by F_perp * t (1 - t) * L / T (a string under
        a point load), capped at DIP_MAX / DIP_MAX_FRAC of its length; the bend springs toward that shape."""
        for s in self.strands:
            target = 0.0
            L = s.current()
            if s.loads and L > 1e-6 and not s.fade:
                t, fx, fy = s.loads[0]
                px, py = s.perp()
                fp = sum(lf[1] * px + lf[2] * py for lf in s.loads)
                tension = max(s.tension(), PULL)
                cap = min(DIP_MAX, DIP_MAX_FRAC * L)
                target = max(-cap, min(cap, fp * t * (1 - t) * L / tension))
                s.dip_t = t
            s.dip_v = (s.dip_v + (target - s.dip) * DIP_K) * DIP_DAMP
            lim = DIP_OVERSHOOT * min(DIP_MAX, DIP_MAX_FRAC * L)
            s.dip = max(-lim, min(lim, s.dip + s.dip_v))
            if not s.loads and abs(s.dip) < 0.05 and abs(s.dip_v) < 0.05:
                s.dip = s.dip_v = 0.0

    def pluck_key(self, key, dv):
        """A foot landed on the strand behind collider key: slack_v = dv, pluck_string = 1 (draw_spider)."""
        s = self.strand_by_key(key)
        if s is not None and not s.fade:
            s.slack_v = dv
            s.pluck = True

    def jump_pluck(self, key, x, y):
        """Jumping off a web (oPlayer_Step_0 L1347-L1360): slack_v += (1 - d / current_length) * sign2(slack_v),
        d = distance of the take-off point from the web's first end."""
        s = self.strand_by_key(key)
        if s is None or s.fade:
            return
        cl = max(s.current(), 1e-6)
        _, t, (px, py) = s.closest(x, y)
        d = math.hypot(px - s.a.x, py - s.a.y)
        s.slack_v += (cl - d) / cl * (1.0 if s.slack_v >= 0 else -1.0)
        s.pluck = True

    def update_fading(self):
        """oWeb_Alarm_0 / oWeb_Step_0 L6-L17: a web with a loose end (a free node holding at most one web) starts
        fading; it is destroyed when its fade_time runs out (Alarm_1)."""
        deg = {}
        for s in self.strands:
            deg[id(s.a)] = deg.get(id(s.a), 0) + 1
            deg[id(s.b)] = deg.get(id(s.b), 0) + 1
        keep = []
        for s in self.strands:
            if s.fade:
                s.fade -= 1
                if s.fade <= 0:
                    continue
            elif any(n.end is None and n is not self.a and deg[id(n)] <= 1 for n in (s.a, s.b)):
                s.fade = FADE_TIME
            keep.append(s)
        self.strands = keep

    # ------------------------------------------------------------------ wrapping round corners
    def wrap_corners(self, world):
        """A strand that would cut through a window bends round the window's corner (a node on the corner that
        follows the window); it unwraps when the straight line no longer passes through the window. DESKTOP."""
        obstacles = getattr(world, 'obstacles', {})
        if not obstacles:
            return
        for s in list(self.strands):
            if s not in self.strands:
                continue
            for key, r in obstacles.items():
                if _inside(r, s.a.x, s.a.y) or _inside(r, s.b.x, s.b.y):
                    continue
                if not _seg_hits_rect(s.a.x, s.a.y, s.b.x, s.b.y, r):
                    continue
                corner = _wrap_corner(s.a.x, s.a.y, s.b.x, s.b.y, r)
                cx, cy = corner[1]
                n = Node(cx, cy, End(cx, cy, key, world))
                n.wrap = (key, corner[0])
                self.nodes.append(n)
                l1 = math.hypot(cx - s.a.x, cy - s.a.y)
                l2 = math.hypot(s.b.x - cx, s.b.y - cy)
                tot = max(1e-6, l1 + l2)
                self.strands.remove(s)
                self.strands += [Strand(s.a, n, s.length * l1 / tot), Strand(n, s.b, s.length * l2 / tot)]
                break
        for n in [n for n in self.nodes if n.wrap]:            # unwrap
            ss = [s for s in self.strands if n in (s.a, s.b)]
            if len(ss) != 2:
                continue
            p = ss[0].a if ss[0].b is n else ss[0].b
            q = ss[1].a if ss[1].b is n else ss[1].b
            r = obstacles.get(n.wrap[0])
            if r is not None and _seg_hits_rect(p.x, p.y, q.x, q.y, r):
                continue
            for s in ss:
                self.strands.remove(s)
            self.strands.append(Strand(p, q, ss[0].length + ss[1].length))
            n.alive = False
        self.nodes = [n for n in self.nodes if n.alive]

    def colliders(self):
        out = []
        for s in self.strands:
            if s.fade:
                continue                                     # a fading web is no longer anything to stand on
            ax, ay, bx, by = s.a.x, s.a.y, s.b.x, s.b.y
            if ax > bx:
                ax, ay, bx, by = bx, by, ax, ay
            ang = abs(math.degrees(math.atan2(by - ay, bx - ax)))
            kind = 'platform' if ang <= WALKABLE_DEG else 'anchor'
            out.append(C.Collider('s%d' % s.id, SOURCE, kind, (ax, ay, bx, by), meta={'strand': s.id}))
        return out

    # ------------------------------------------------------------------ drawing helpers
    @property
    def webs(self):
        return self.strands

    def lines(self):
        return [(s.a.x, s.a.y, s.b.x, s.b.y) for s in self.strands if not s.fade]

    def fading_lines(self):
        """[(x1, y1, x2, y2, alpha)] of the webs fading out (oWeb_Draw_0 L3: alpha eases toward
        1 - (1 - alarm[1] / fade_time)^2; the 0.25 lerp is left out)."""
        return [(s.a.x, s.a.y, s.b.x, s.b.y, 1 - (1 - s.fade / FADE_TIME) ** 2) for s in self.strands if s.fade]

    def draw_segments(self):
        """Line segments of the anchored webs as drawn: straight, or as draw_rope wobbles while their slack is not 0
        (at most COMPLEX_WEBS of them, oWeb_Draw_0 L19-L25)."""
        out, complex_drawn = [], 0
        for s in self.strands:
            if s.fade:
                continue
            if s.dip:                                        # bent under a load: a kink at the load
                k = s.point(s.dip_t)
                out += [(s.a.x, s.a.y, k[0], k[1]), (k[0], k[1], s.b.x, s.b.y)]
            elif s.slack and complex_drawn < COMPLEX_WEBS:
                complex_drawn += 1
                pts = rope_points(s.a.x, s.a.y, s.b.x, s.b.y, s.slack)
                out += [(p[0], p[1], q[0], q[1]) for p, q in zip(pts, pts[1:])]
            else:
                out.append((s.a.x, s.a.y, s.b.x, s.b.y))
        return out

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
        self.nodes, self.strands = [], []
        self.a = None
        self.shot = None
        world.set_source(SOURCE, [])
