"""Source-independent collision geometry for the desktop world.

Every detector (outer windows, browser DOM, later Windows UI Automation and image segmentation) produces Collider
objects for its SOURCE; the World merges them. Geometry is in game pixels (physical desktop pixels / scale).

Kinds:
  'box'      solid rectangle (l, t, r, b): stand on top, collide with sides and underside (outer windows)
  'platform' one-way segment (x1, y1) -> (x2, y2), x1 < x2: solid only from above, so the spider can jump up
             through it and land on it; a sloped segment is a ramp (DOM elements, later image ramps)
  'anchor'   segment that webs can attach to but that has no collision (e.g. an element's bottom edge)
Each collider has a stable id within its source; when a later update moves it, the World records its velocity
(px per update and px/s) so a spider standing on it, or a web anchored to it, rides along.
"""
import math
import time


SKIN = 2.0            # px: a circle resting this close to a one-way platform still stands on it (moving ropes too)


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


class Collider:
    __slots__ = ('cid', 'source', 'kind', 'geom', 'anchorable', 'meta', 'vel', '_bounds')

    def __init__(self, cid, source, kind, geom, anchorable=True, meta=None):
        self.cid, self.source, self.kind = cid, source, kind
        self.geom = tuple(float(v) for v in geom)
        self.anchorable = anchorable
        self.meta = meta or {}
        self.vel = (0.0, 0.0)          # game px/s, from consecutive updates
        self._bounds = None

    @property
    def key(self):
        return (self.source, self.cid)

    def origin(self):
        return self.geom[0], self.geom[1]

    def bounds(self):
        b = self._bounds
        if b is None or b[0] is not self.geom:             # cached per geometry (geom is replaced, never mutated)
            g = self.geom
            v = g if self.kind == 'box' else (min(g[0], g[2]), min(g[1], g[3]), max(g[0], g[2]), max(g[1], g[3]))
            b = self._bounds = (g, v)
        return b[1]

    def top_at(self, x):
        """y of the walkable top at column x, or None."""
        g = self.geom
        if self.kind == 'box':
            return g[1] if g[0] <= x <= g[2] else None
        if self.kind == 'anchor':
            return None
        if not (g[0] <= x <= g[2]) or g[2] == g[0]:
            return None if not (g[0] <= x <= g[2]) else min(g[1], g[3])
        return g[1] + (g[3] - g[1]) * (x - g[0]) / (g[2] - g[0])


def platform(cid, source, x1, y1, x2, y2, **kw):
    if x2 < x1:
        x1, y1, x2, y2 = x2, y2, x1, y1
    return Collider(cid, source, 'platform', (x1, y1, x2, y2), **kw)


def box(cid, source, l, t, r, b, **kw):
    return Collider(cid, source, 'box', (l, t, r, b), **kw)


class World:
    """The room is the union of the monitors' work areas (open where monitors adjoin); colliders come from sources.
    A box that contains the spider's centre (a window opened on top of it) is ignored until the spider leaves it."""
    def __init__(self, works, boxes=None):
        self.works = [tuple(map(float, w)) for w in works]
        self.sources = {}              # source -> {cid: Collider}
        self.moved = {}                # (source, cid) -> (dx, dy) since the previous update of that source
        self.stamp = {}                # source -> time of the last update
        self.filter = None             # optional filter(source, colliders) -> colliders (visual check)
        self.obstacles = {}            # key -> (l, t, r, b): rectangles webs bend round (windows)
        self.boards = []               # desktop.skateboard.Skateboard instances
        self.web_pull = {}             # window id -> (fx, fy) N: pull of the webs attached to it
        self.frames = {}               # source -> (origin x, origin y, scroll x, scroll y) game px: page coordinates
                                       # of a page / app source, so web ends survive scrolling and re-rendering
        if boxes:
            self.set_boxes(boxes)

    # -------------------------------------------------------------- updates
    def set_source(self, source, colliders, now=None):
        if self.filter is not None and source != 'windows':
            colliders = self.filter(source, colliders)
        now = time.perf_counter() if now is None else now
        old = self.sources.get(source, {})
        dt = max(1e-3, now - self.stamp.get(source, now - 1.0))
        new = {}
        for c in colliders:
            o = old.get(c.cid)
            if o is not None and o.kind == c.kind:
                (x0, y0), (x1, y1) = o.origin(), c.origin()
                dx, dy = x1 - x0, y1 - y0
                if dx or dy:
                    self.moved[c.key] = (self.moved.get(c.key, (0, 0))[0] + dx,
                                         self.moved.get(c.key, (0, 0))[1] + dy)
                c.vel = (dx / dt, dy / dt)
            new[c.cid] = c
        self.sources[source] = new
        self.stamp[source] = now

    def clear_source(self, source):
        self.sources.pop(source, None)
        self.frames.pop(source, None)

    def set_boxes(self, boxes, source='windows'):
        """Compatibility: {id: (l, t, r, b)} as solid boxes (outer-window fallback)."""
        self.set_source(source, [box(k, source, *b) for k, b in boxes.items()])

    @property
    def boxes(self):
        return {c.cid: c.geom for c in self.sources.get('windows', {}).values()}

    def colliders(self):
        for s in self.sources.values():
            yield from s.values()

    def get(self, key):
        s = self.sources.get(key[0])
        return s.get(key[1]) if s else None

    def near(self, x, y, radius):
        """Colliders whose bounds come within `radius` of (x, y)."""
        out = []
        for c in self.colliders():
            l, t, r, b = c.bounds()
            if l - radius <= x <= r + radius and t - radius <= y <= b + radius:
                out.append(c)
        return out

    # -------------------------------------------------------------- room
    def inside_room(self, x, y):
        return any(w[0] <= x <= w[2] and w[1] <= y <= w[3] for w in self.works)

    def work_of(self, x, y):
        best, bd = None, None
        for w in self.works:
            dx = max(w[0] - x, 0, x - w[2])
            dy = max(w[1] - y, 0, y - w[3])
            d = dx * dx + dy * dy
            if bd is None or d < bd:
                best, bd = w, d
        return best

    def spawn_point(self, r):
        w = self.works[0]
        return (w[0] + w[2]) / 2, w[3] - r

    # -------------------------------------------------------------- queries
    def surface_below(self, x, y, maxd, cands=None):
        """Highest walkable top at column x within [y, y + maxd]: (top_y, key or 'floor') or None."""
        best = None
        for w in self.works:
            if w[0] <= x <= w[2] and y <= w[3] <= y + maxd:
                best = (w[3], 'floor') if best is None or w[3] < best[0] else best
        for c in (cands if cands is not None else self.colliders()):
            t = c.top_at(x)
            if t is not None and y <= t <= y + maxd and (best is None or t < best[0]):
                best = (t, c.key)
        return best

    def raycast(self, x0, y0, x1, y1, skip=(), skip_sources=()):
        """First hit of the segment against anchorable colliders and the room's outer edges:
        (x, y, key or 'edge')."""
        best_t, hit = None, None
        dx, dy = x1 - x0, y1 - y0
        for c in self.colliders():
            if not c.anchorable or c.key in skip or c.source in skip_sources:
                continue
            g = c.geom
            if c.kind == 'box':
                if g[0] < x0 < g[2] and g[1] < y0 < g[3]:
                    continue
                t = _ray_box(x0, y0, dx, dy, g)
            else:
                t = _ray_segment(x0, y0, dx, dy, g)
            if t is not None and (best_t is None or t < best_t):
                best_t, hit = t, c.key
        # The room edge: the ray is sampled at steps of 1/n (about one px); it stops at the last sample still inside
        # the room. The exit parameter is found analytically (segment clipped against the work areas), so the
        # result equals stepping sample by sample without the per-pixel loop.
        n = max(1, int(math.hypot(dx, dy)))
        t0 = 0.0
        while True:
            t_exit = self._room_exit(x0, y0, dx, dy, t0)
            if t_exit is None:
                break
            i = int(math.floor(t_exit * n + 1e-9)) + 1               # first sample past the exit
            if i > n or (best_t is not None and i / n >= best_t):
                break
            if self.inside_room(x0 + dx * i / n, y0 + dy * i / n):
                t0 = i / n                                           # a sliver narrower than one sample (a corner
                continue                                             # where monitors meet): stepping passes it
            tt = (i - 1) / n
            return x0 + dx * tt, y0 + dy * tt, 'edge'
        if best_t is not None:
            return x0 + dx * best_t, y0 + dy * best_t, hit
        return None

    def _room_exit(self, x0, y0, dx, dy, t=0.0):
        """Largest t in [t, 1] up to which the segment stays inside the union of the work areas (closed
        rectangles), or None if it never leaves. Returns the start t when that point is already outside."""
        while True:
            px, py = x0 + dx * t, y0 + dy * t
            best = None
            for w in self.works:
                if not (w[0] <= px <= w[2] and w[1] <= py <= w[3]):
                    continue
                hi = 1.0                                             # where the segment leaves this rectangle
                for p, d, lo_, hi_ in ((x0, dx, w[0], w[2]), (y0, dy, w[1], w[3])):
                    if d > 0:
                        hi = min(hi, (hi_ - p) / d)
                    elif d < 0:
                        hi = min(hi, (lo_ - p) / d)
                if best is None or hi > best:
                    best = hi
            if best is None:
                return t
            if best >= 1.0:
                return None
            if best <= t + 1e-12:
                # on the shared boundary: step just past it to see whether a neighbouring area continues the room
                nt = t + 1e-9
                if not self.inside_room(x0 + dx * nt, y0 + dy * nt):
                    return t
                t = nt
                continue
            t = best


def _ray_box(x0, y0, dx, dy, b):
    t0, t1 = 0.0, 1.0
    for p, d, lo, hi in ((x0, dx, b[0], b[2]), (y0, dy, b[1], b[3])):
        if abs(d) < 1e-12:
            if p < lo or p > hi:
                return None
            continue
        a, c = (lo - p) / d, (hi - p) / d
        if a > c:
            a, c = c, a
        t0, t1 = max(t0, a), min(t1, c)
        if t0 > t1:
            return None
    return t0


def _ray_segment(x0, y0, dx, dy, g):
    ex, ey = g[2] - g[0], g[3] - g[1]
    den = dx * ey - dy * ex
    if abs(den) < 1e-12:
        return None
    t = ((g[0] - x0) * ey - (g[1] - y0) * ex) / den
    u = ((g[0] - x0) * dy - (g[1] - y0) * dx) / den
    return t if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0 else None


def resolve_circle(sp, r, cands, inside, prev, drop_through=False):
    """Push a circle (sp.x, sp.y, radius r) out of the given colliders. `prev` = centre before this step (one-way
    platforms only block a circle that was above them). Calls sp.contact(nx, ny, key). Updates `inside`."""
    for c in cands:
        g = c.geom
        if c.kind == 'box':
            if g[0] < sp.x < g[2] and g[1] < sp.y < g[3]:
                inside.add(c.key)
                continue
            cx, cy = clamp(sp.x, g[0], g[2]), clamp(sp.y, g[1], g[3])
            dx, dy = sp.x - cx, sp.y - cy
            d = math.hypot(dx, dy)
            if c.key in inside:
                if d >= r:
                    inside.discard(c.key)
                continue
            if d < r:
                nx, ny = (dx / d, dy / d) if d > 1e-9 else (0.0, -1.0)
                sp.x, sp.y = cx + nx * r, cy + ny * r
                sp.contact(nx, ny, c.key)
        elif c.kind == 'platform' and not drop_through:
            x1, y1, x2, y2 = g
            ex, ey = x2 - x1, y2 - y1
            L = math.hypot(ex, ey)
            if L < 1e-9:
                continue
            nx, ny = ey / L, -ex / L                     # upward normal (x1 < x2, y down)
            s_now = (sp.x - x1) * nx + (sp.y - y1) * ny
            s_prev = (prev[0] - x1) * nx + (prev[1] - y1) * ny
            if s_now >= r + SKIN or s_prev < r - 6:      # not touching, or came from below / the side
                continue
            u = ((sp.x - x1) * ex + (sp.y - y1) * ey) / (L * L)
            if u < 0 or u > 1:                           # past an end: only the end point (rounded edge)
                px, py = (x1, y1) if u < 0 else (x2, y2)
                dx, dy = sp.x - px, sp.y - py
                d = math.hypot(dx, dy)
                if d >= r or d < 1e-9 or dy > 0:
                    continue
                ux, uy = dx / d, dy / d
                sp.x, sp.y = px + ux * r, py + uy * r
                sp.contact(ux, uy, c.key)
                continue
            if (sp.vx * nx + sp.vy * ny) > 0 and s_now > 0:
                continue
            if s_now < r:
                sp.x += nx * (r - s_now)
                sp.y += ny * (r - s_now)
            sp.contact(nx, ny, c.key)                    # resting within SKIN still counts as standing on it
