"""Spider simulation for the desktop prototype: physics from sim/webbed_model.py (recovered / validated against the
original), a desktop world (monitor work areas + application windows as solid boxes), and a procedural leg/body
animation that only approximates draw_spider.

Units: game pixels and px/s, 60 Hz fixed step, like the original (room_speed 60, Box2D 1/60, 0.03 m/px).
Provenance tags used below:
  VALIDATED   - measured against the running original (docs/P1_REVERSE_ENGINEERING.md)
  RECOVERED   - read from the binary, not yet validated in motion
  APPROX      - structure from the binary, numbers/geometry guessed
  PLACEHOLDER - not recovered; stand-in behaviour
  DESKTOP     - desktop-specific design, no counterpart in the game
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'sim'))
import webbed_model as m   # noqa: E402

H = 1.0 / m.ROOM_SPEED
R = 11.0                                   # player circle radius px (RECOVERED)
MASS = m.player_mass_kg()                  # VALIDATED via drag / free fall
G_PXPS2 = m.GRAVITY_MPS2[1] / m.M_PER_PX   # 333.3 px/s^2 (VALIDATED)
JUMP_PXPS = m.JUMP_POWER * m.ROOM_SPEED    # 4 px/step (VALIDATED)
COYOTE = 5                                 # frames (RECOVERED)
RESTITUTION = m.PLAYER_RESTITUTION         # 0.15 (VALIDATED head bump)
BOX2D_BOUNCE_MIN = 1.0 / m.M_PER_PX        # Box2D b2_velocityThreshold 1 m/s: slower contacts do not bounce
AIR_CONTROL_N = 1.0                        # PLACEHOLDER: an air force exists (analyze_grapple excludes hm frames)
SHOT_SPEED = m.WEB_SHOT_SPEED              # 35 px/frame (VALIDATED)
MAX_GDIST = 600                            # RECOVERED
SHOOT_TIME = 10                            # frames (RECOVERED value; animation APPROX)
LEGSPAN = 30                               # skin 0 (RECOVERED)
HIPSPAN = 10


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def lerp(a, b, t):
    return a + (b - a) * t


class Input:
    def __init__(self):
        self.hm = 0
        self.jump_pressed = False
        self.grapple = False
        self.aim = (0.0, 0.0)


class World:
    """DESKTOP: the room is the union of the monitors' work areas (rects l, t, r, b in game px); application windows
    are solid boxes {id: (l, t, r, b)}. A box that contains the spider's centre (a window opened on top of it) is
    ignored until the spider leaves it."""
    def __init__(self, works, boxes=None):
        self.works = [tuple(map(float, w)) for w in works]
        self.boxes = {}
        self.moved = {}
        self.set_boxes(boxes or {})

    def set_boxes(self, boxes):
        old = self.boxes
        self.boxes = {k: tuple(map(float, b)) for k, b in boxes.items()}
        self.moved = {k: (b[0] - old[k][0], b[1] - old[k][1]) for k, b in self.boxes.items()
                      if k in old and (b[0] != old[k][0] or b[1] != old[k][1])
                      and b[2] - b[0] == old[k][2] - old[k][0] and b[3] - b[1] == old[k][3] - old[k][1]}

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

    def spawn_point(self):
        w = self.works[0]
        return (w[0] + w[2]) / 2, w[3] - R

    # -------------------------------------------------------------- queries
    def surface_below(self, x, y, maxd):
        """Highest walkable top at column x within [y, y + maxd]: (top_y, box_id) or None."""
        best = None
        for w in self.works:
            if w[0] <= x <= w[2] and y <= w[3] <= y + maxd:
                best = (w[3], 'floor') if best is None or w[3] < best[0] else best
        for k, b in self.boxes.items():
            if b[0] <= x <= b[2] and y <= b[1] <= y + maxd:
                best = (b[1], k) if best is None or b[1] < best[0] else best
        return best

    def raycast(self, x0, y0, x1, y1, skip=None):
        """First hit of the segment against window boxes and the room's outer edges: (x, y, box_id or 'edge')."""
        best_t, hit = None, None
        dx, dy = x1 - x0, y1 - y0
        for k, b in self.boxes.items():
            if k == skip or (b[0] < x0 < b[2] and b[1] < y0 < b[3]):
                continue
            t0, t1 = 0.0, 1.0
            ok = True
            for p, d, lo, hi in ((x0, dx, b[0], b[2]), (y0, dy, b[1], b[3])):
                if abs(d) < 1e-12:
                    if p < lo or p > hi:
                        ok = False
                        break
                    continue
                a, c = (lo - p) / d, (hi - p) / d
                if a > c:
                    a, c = c, a
                t0, t1 = max(t0, a), min(t1, c)
                if t0 > t1:
                    ok = False
                    break
            if ok and (best_t is None or t0 < best_t):
                best_t, hit = t0, k
        # leaving the room: walk the segment in 1 px steps until outside every work area
        n = max(1, int(math.hypot(dx, dy)))
        for i in range(1, n + 1):
            t = i / n
            if best_t is not None and t >= best_t:
                break
            if not self.inside_room(x0 + dx * t, y0 + dy * t):
                tt = (i - 1) / n
                return x0 + dx * tt, y0 + dy * tt, 'edge'
        if best_t is not None:
            return x0 + dx * best_t, y0 + dy * best_t, hit
        return None


class Leg:
    def __init__(self, side, rank):
        self.side, self.rank = side, rank          # side -1 left / +1 right, rank 0 (front) .. 3
        self.foot = [0.0, 0.0]
        self.planted = False
        self.step_from = None
        self.step_to = None
        self.step_t = 0.0


class Spider:
    def __init__(self, world, x=None, y=None):
        self.world = world
        sx, sy = world.spawn_point()
        self.x = sx if x is None else x
        self.y = sy if y is None else y
        self.vx = self.vy = 0.0
        self.grounded = False
        self.ground_id = None
        self.coyote = 0
        self.facing = 1
        self.tilt = 0.0
        self.frame = 0
        self.shot = None            # dict(x, y, gh, gv, travelled)
        self.anchor = None          # (gx, gy)
        self.anchor_box = None      # (box id, dx, dy) when attached to a window
        self.grapple_was = False
        self.shoot_anim = 0
        self.inside = set()         # boxes that contained the centre (ignored until left)
        self.legs = [Leg(s, k) for k in range(4) for s in (-1, 1)]
        self.walk_phase = 0.0
        self.aim = (self.x, self.y - 50)
        for leg in self.legs:
            leg.foot = list(self.rest_foot(leg))
            leg.planted = True

    # ------------------------------------------------------------------ geometry
    def hip(self, leg):
        return self.x + leg.side * (HIPSPAN / 2) * (0.4 + 0.2 * leg.rank), self.y - 1      # APPROX

    def rest_x(self, leg):
        return self.x + leg.side * (9 + 5.4 * (3 - leg.rank))                               # APPROX

    def rest_foot(self, leg):
        hx, hy = self.hip(leg)
        x = self.rest_x(leg)
        for k in range(12):                       # foot over an edge: pull it in until it finds the surface
            fx = lerp(x, self.x, k / 11.0)
            s = self.world.surface_below(fx, hy - 2, R + 8)
            if s:
                return fx, s[0]
        return x, self.y + R

    def spinneret(self):
        return self.x, self.y - 4              # APPROX (live W1: sx, sy ~ (-1, -4) from the body centre)

    # ------------------------------------------------------------------ simulation
    def follow_world(self):
        """DESKTOP: windows move between frames; carry the spider and the web anchor along."""
        mv = self.world.moved
        if self.grounded and self.ground_id in mv:
            dx, dy = mv[self.ground_id]
            self.x += dx
            self.y += dy
            for leg in self.legs:
                leg.foot[0] += dx
                leg.foot[1] += dy
        if self.anchor_box:
            k, ox, oy = self.anchor_box
            b = self.world.boxes.get(k)
            if b is None:                      # window closed / minimised: the web lets go
                self.anchor = self.anchor_box = None
                self.shot = None
            else:
                self.anchor = (b[0] + ox, b[1] + oy)
        self.world.moved = {}

    def step(self, inp):
        self.frame += 1
        self.aim = inp.aim
        self.follow_world()
        if inp.jump_pressed and (self.grounded or self.coyote > 0) and self.anchor is None:
            self.vy = -JUMP_PXPS                                         # VALIDATED
            self.grounded = False
            self.coyote = 0
        self.update_grapple(inp)
        fx = fy = 0.0                                                   # N
        if self.grounded:
            fx += m.walk_level_force_n(self.vx / m.ROOM_SPEED, inp.hm)  # VALIDATED on level ground (M2)
        else:
            fx += inp.hm * AIR_CONTROL_N                                # PLACEHOLDER
        if self.anchor is not None:
            gx, gy = self.anchor
            d = m.player_bbox_distance(self.x, self.y, 0.0, gx, gy)     # VALIDATED (W1)
            px, py = m.grapple_pull_force(d, self.vx / m.ROOM_SPEED, self.vy / m.ROOM_SPEED,
                                          m.point_direction(self.x, self.y, gx, gy), m.PULL_POWER, MASS)
            fx += px
            fy += py
        dax, day = m.player_air_drag_accel_pxps2(self.vx, self.vy)      # VALIDATED (M3, W1)
        self.vx += (fx / MASS / m.M_PER_PX + dax) * H                   # Box2D semi-implicit Euler (VALIDATED)
        self.vy += (fy / MASS / m.M_PER_PX + day + G_PXPS2) * H
        if self.grounded and inp.hm == 0 and abs(self.vx) < 1e-3:
            self.vx = 0.0
        self.x += self.vx * H
        self.y += self.vy * H
        was_grounded = self.grounded
        self.grounded, self.ground_id = False, None
        self.collide()
        if was_grounded and not self.grounded:
            self.coyote = COYOTE
        elif self.coyote > 0:
            self.coyote -= 1
        if inp.hm:
            self.facing = 1 if inp.hm > 0 else -1
        self.animate()

    def contact(self, nx, ny, ident):
        """Resolve velocity against a contact normal (restitution VALIDATED, bounce threshold Box2D)."""
        vn = self.vx * nx + self.vy * ny
        if vn < 0:
            e = RESTITUTION if -vn > BOX2D_BOUNCE_MIN else 0.0
            self.vx -= (1 + e) * vn * nx
            self.vy -= (1 + e) * vn * ny
        if ny < -0.7:
            self.grounded, self.ground_id = True, ident

    def collide(self):
        w = self.world
        for _ in range(2):
            # windows: circle vs box
            for k, b in w.boxes.items():
                inside = b[0] < self.x < b[2] and b[1] < self.y < b[3]
                if inside:
                    self.inside.add(k)
                    continue
                if k in self.inside:
                    if math.hypot(self.x - clamp(self.x, b[0], b[2]), self.y - clamp(self.y, b[1], b[3])) >= R:
                        self.inside.discard(k)
                    continue
                cx, cy = clamp(self.x, b[0], b[2]), clamp(self.y, b[1], b[3])
                dx, dy = self.x - cx, self.y - cy
                d = math.hypot(dx, dy)
                if d < R:
                    nx, ny = (dx / d, dy / d) if d > 1e-9 else (0.0, -1.0)
                    self.x, self.y = cx + nx * R, cy + ny * R
                    self.contact(nx, ny, k)
            self.inside &= set(w.boxes)
            # room edges: a side is open where another monitor's work area continues
            wk = w.work_of(self.x, self.y)
            if self.y + R > wk[3] and not w.inside_room(self.x, wk[3] + R + 1):
                self.y = wk[3] - R
                self.contact(0.0, -1.0, 'floor')
            if self.y - R < wk[1] and not w.inside_room(self.x, wk[1] - R - 1):
                self.y = wk[1] + R
                self.contact(0.0, 1.0, 'ceiling')
            if self.x - R < wk[0] and not w.inside_room(wk[0] - R - 1, self.y):
                self.x = wk[0] + R
                self.contact(1.0, 0.0, 'wall')
            if self.x + R > wk[2] and not w.inside_room(wk[2] + R + 1, self.y):
                self.x = wk[2] - R
                self.contact(-1.0, 0.0, 'wall')
            if not w.inside_room(self.x, self.y):
                wk = w.work_of(self.x, self.y)
                self.x, self.y = clamp(self.x, wk[0] + R, wk[2] - R), clamp(self.y, wk[1] + R, wk[3] - R)

    def update_grapple(self, inp):
        pressed = inp.grapple and not self.grapple_was
        self.grapple_was = inp.grapple
        if not inp.grapple:                         # release on button up (VALIDATED W1)
            self.shot = None
            self.anchor = self.anchor_box = None
            return
        if pressed and self.shot is None and self.anchor is None:
            sx, sy = self.spinneret()
            d = m.point_direction(sx, sy, inp.aim[0], inp.aim[1])
            self.shot = {'x': sx, 'y': sy, 'gh': m.lengthdir_x(SHOT_SPEED, d), 'gv': m.lengthdir_y(SHOT_SPEED, d),
                         'travelled': 0.0}          # launch VALIDATED (W1)
            self.shoot_anim = SHOOT_TIME
        s = self.shot
        if s is not None and self.anchor is None:
            nx, ny = s['x'] + s['gh'], s['y'] + s['gv']
            hit = self.world.raycast(s['x'], s['y'], nx, ny)
            if hit:
                hx, hy, k = hit
                self.anchor = (hx, hy)              # attach; retract set: pull (VALIDATED W1)
                b = self.world.boxes.get(k)
                self.anchor_box = (k, hx - b[0], hy - b[1]) if b else None
                s['x'], s['y'] = hx, hy
            else:
                s['x'], s['y'] = nx, ny
                s['travelled'] += SHOT_SPEED
                if s['travelled'] > MAX_GDIST:
                    self.shot = None                # PLACEHOLDER: out of reach, the shot just disappears

    # ------------------------------------------------------------------ animation (APPROX)
    def animate(self):
        if self.shoot_anim > 0:
            self.shoot_anim -= 1
        target_tilt = 0.0 if self.grounded else clamp(-self.vx * 0.08, -25, 25)
        self.tilt = lerp(self.tilt, target_tilt, 0.2)                    # tilt_acc 0.2 (RECOVERED), target APPROX
        v = self.vx / m.ROOM_SPEED
        self.walk_phase += abs(v) * 0.35
        for leg in self.legs:
            hx, hy = self.hip(leg)
            if self.grounded and self.anchor is None:
                if leg.step_to is not None:
                    leg.step_t += 1.0 / 4
                    t = min(1.0, leg.step_t)
                    leg.foot[0] = lerp(leg.step_from[0], leg.step_to[0], t)
                    leg.foot[1] = lerp(leg.step_from[1], leg.step_to[1], t) - math.sin(t * math.pi) * 4
                    if t >= 1.0:
                        leg.step_to = None
                    continue
                rx, ry = self.rest_foot(leg)
                tx = rx + v * 6                                           # land ahead by half a gait cycle
                s = self.world.surface_below(tx, hy - 2, R + 8)
                ty = s[0] if s else ry
                if not s:
                    tx = rx
                group = (leg.rank + (leg.side > 0)) % 2                   # alternating tetrapod gait
                off = abs(leg.foot[0] - tx) > 5 or abs(leg.foot[1] - ty) > 3
                if off and (abs(v) < 0.3 or (self.frame // 4) % 2 == group or not leg.planted):
                    leg.step_from = tuple(leg.foot)
                    leg.step_to = (tx, ty)
                    leg.step_t = 0.0 if leg.planted else 0.5
                leg.planted = True
            else:
                leg.planted = False
                leg.step_to = None
                dx = leg.side * (8 + 5 * (3 - leg.rank))
                dy = 6 + 3 * leg.rank if self.anchor is None else -2 + 4 * leg.rank
                tx = hx + dx - self.vx * 0.02
                ty = hy + dy - self.vy * 0.02
                leg.foot[0] = lerp(leg.foot[0], tx, 0.35)
                leg.foot[1] = lerp(leg.foot[1], ty, 0.35)
            ddx, ddy = leg.foot[0] - hx, leg.foot[1] - hy
            dd = math.hypot(ddx, ddy)
            if dd > LEGSPAN:
                leg.foot[0], leg.foot[1] = hx + ddx * LEGSPAN / dd, hy + ddy * LEGSPAN / dd

    def state(self):
        return 'grapple' if self.anchor else 'air' if not self.grounded else 'walk' if abs(self.vx) > 5 else 'idle'
