"""Spider simulation for the desktop prototype: physics from sim/webbed_model.py (recovered / validated against the
original), plus a procedural leg/body animation that only approximates draw_spider.

Units: game pixels and px/s, 60 Hz fixed step, like the original (room_speed 60, Box2D 1/60, 0.03 m/px).
Provenance tags used below:
  VALIDATED   - measured against the running original (docs/P1_REVERSE_ENGINEERING.md)
  RECOVERED   - read from the binary, not yet validated in motion
  APPROX      - structure from the binary, numbers/geometry guessed
  PLACEHOLDER - not recovered; stand-in behaviour
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'sim'))
import webbed_model as m   # noqa: E402

H = 1.0 / m.ROOM_SPEED
R = 11.0                                   # player circle radius px (RECOVERED)
MASS = m.player_mass_kg()                  # 0.5 * pi * 0.33^2 kg (VALIDATED via drag / free fall)
G_PXPS2 = m.GRAVITY_MPS2[1] / m.M_PER_PX   # 333.3 px/s^2 (VALIDATED)
JUMP_PXPS = m.JUMP_POWER * m.ROOM_SPEED if hasattr(m, 'JUMP_POWER') else 240.0   # 4 px/step (VALIDATED)
COYOTE = 5                                 # frames (RECOVERED)
RESTITUTION = m.PLAYER_RESTITUTION if hasattr(m, 'PLAYER_RESTITUTION') else 0.15  # VALIDATED (head bump)
BOX2D_BOUNCE_MIN = 1.0 / m.M_PER_PX        # Box2D b2_velocityThreshold 1 m/s: slower contacts do not bounce
AIR_CONTROL_N = 1.0                        # PLACEHOLDER: an air force exists (analyze_grapple excludes hm frames)
SHOT_SPEED = m.WEB_SHOT_SPEED              # 35 px/frame (VALIDATED)
MAX_GDIST = 600                            # RECOVERED
SHOOT_TIME = 10                            # frames of head_shoot animation (RECOVERED value, use APPROX)

LEGSPAN = 30                               # skin 0 (RECOVERED)
HIPSPAN = 10
N_LEGS = 8


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def lerp(a, b, t):
    return a + (b - a) * t


def rlerp(a, b, t):
    return a + m.angle_difference(b, a) * t if hasattr(m, 'angle_difference') else lerp(a, b, t)


class Input:
    def __init__(self):
        self.hm = 0
        self.jump_pressed = False
        self.grapple = False
        self.aim = (0.0, 0.0)


class World:
    """Axis-aligned room: the screen's work area in game px. Surfaces: floor, ceiling, left and right walls."""
    def __init__(self, w, h):
        self.w, self.h = float(w), float(h)

    def ray_to_edge(self, x, y, dx, dy):
        """First screen-edge point hit by the ray from (x, y) along (dx, dy)."""
        ts = []
        if dx > 0:
            ts.append((self.w - x) / dx)
        elif dx < 0:
            ts.append(-x / dx)
        if dy > 0:
            ts.append((self.h - y) / dy)
        elif dy < 0:
            ts.append(-y / dy)
        t = min(t for t in ts if t >= 0) if ts else 0.0
        return x + dx * t, y + dy * t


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
        self.x = world.w / 2 if x is None else x
        self.y = world.h - R if y is None else y
        self.vx = self.vy = 0.0
        self.grounded = False
        self.coyote = 0
        self.facing = 1
        self.tilt = 0.0
        self.frame = 0
        self.shot = None            # dict(x, y, gh, gv, travelled)
        self.anchor = None          # (gx, gy) when attached
        self.grapple_was = False
        self.shoot_anim = 0
        self.legs = [Leg(s, k) for k in range(4) for s in (-1, 1)]
        self.walk_phase = 0.0
        self.aim = (self.x, self.y - 50)
        for leg in self.legs:
            leg.foot = list(self.rest_foot(leg))
            leg.planted = True

    # ------------------------------------------------------------------ geometry
    def hip(self, leg):
        # APPROX: hips spread over hipspan around the body centre
        return self.x + leg.side * (HIPSPAN / 2) * (0.4 + 0.2 * leg.rank), self.y - 1

    def rest_foot(self, leg):
        # APPROX: feet fanned out on the floor, front pair furthest
        return self.x + leg.side * (9 + 6 * (3 - leg.rank) * 0.9), self.world.h

    def spinneret(self):
        return self.x, self.y - 4              # APPROX (live W1: sx, sy ~ (-1, -4) from the body centre)

    # ------------------------------------------------------------------ simulation
    def step(self, inp):
        self.frame += 1
        self.aim = inp.aim
        w = self.world
        # jump (VALIDATED: vy = -jump_power px/step, then the step's gravity + drag)
        if inp.jump_pressed and (self.grounded or self.coyote > 0) and self.anchor is None:
            self.vy = -JUMP_PXPS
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
        ax = fx / MASS / m.M_PER_PX + dax
        ay = fy / MASS / m.M_PER_PX + day + G_PXPS2
        # Box2D semi-implicit Euler (VALIDATED)
        self.vx += ax * H
        self.vy += ay * H
        if self.grounded and inp.hm == 0 and abs(self.vx) < 1e-3:
            self.vx = 0.0
        self.x += self.vx * H
        self.y += self.vy * H
        was_grounded = self.grounded
        self.grounded = False
        if self.y + R >= w.h:                       # floor
            self.y = w.h - R
            if self.vy > BOX2D_BOUNCE_MIN:
                self.vy = -RESTITUTION * self.vy
            elif self.vy > 0:
                self.vy = 0.0
            if self.vy >= 0:
                self.grounded = True
        if self.y - R <= 0:                         # ceiling (VALIDATED restitution 0.15)
            self.y = R
            if self.vy < 0:
                self.vy = -RESTITUTION * self.vy if -self.vy > BOX2D_BOUNCE_MIN else 0.0
        if self.x - R <= 0:
            self.x = R
            if self.vx < 0:
                self.vx = -RESTITUTION * self.vx if -self.vx > BOX2D_BOUNCE_MIN else 0.0
        if self.x + R >= w.w:
            self.x = w.w - R
            if self.vx > 0:
                self.vx = -RESTITUTION * self.vx if self.vx > BOX2D_BOUNCE_MIN else 0.0
        if was_grounded and not self.grounded:
            self.coyote = COYOTE
        elif self.coyote > 0:
            self.coyote -= 1
        if inp.hm:
            self.facing = 1 if inp.hm > 0 else -1
        self.animate(inp)

    def update_grapple(self, inp):
        pressed = inp.grapple and not self.grapple_was
        self.grapple_was = inp.grapple
        if not inp.grapple:                         # release on button up (VALIDATED W1)
            self.shot = None
            self.anchor = None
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
            w = self.world
            if not (0 <= nx <= w.w and 0 <= ny <= w.h):
                hx, hy = w.ray_to_edge(s['x'], s['y'], s['gh'], s['gv'])
                self.anchor = (hx, hy)              # attach to the screen edge (retract set: pull, VALIDATED W1)
                s['x'], s['y'] = hx, hy
            else:
                s['x'], s['y'] = nx, ny
                s['travelled'] += SHOT_SPEED
                if s['travelled'] > MAX_GDIST:
                    self.shot = None                # PLACEHOLDER: out of reach, the shot just disappears

    # ------------------------------------------------------------------ animation (APPROX)
    def animate(self, inp):
        if self.shoot_anim > 0:
            self.shoot_anim -= 1
        target_tilt = 0.0 if self.grounded else clamp(-self.vx * 0.08, -25, 25)
        self.tilt = lerp(self.tilt, target_tilt, 0.2)                    # tilt_acc 0.2 (RECOVERED), target APPROX
        speed = abs(self.vx) / m.ROOM_SPEED
        self.walk_phase += speed * 0.35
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
                v = self.vx / m.ROOM_SPEED
                tx = rx + v * 6                                           # land ahead by half a gait cycle
                group = (leg.rank + (leg.side > 0)) % 2                   # alternating tetrapod gait
                if abs(leg.foot[0] - tx) > 5 and (abs(v) < 0.3 or (self.frame // 4) % 2 == group):
                    leg.step_from = tuple(leg.foot)
                    leg.step_to = (tx, ry)
                    leg.step_t = 0.0
                elif not leg.planted:
                    leg.foot = [tx, ry]
                leg.planted = True
                if abs(leg.foot[1] - ry) > 0.5 and leg.step_to is None:   # landed: feet settle on the floor
                    leg.foot[1] = lerp(leg.foot[1], ry, 0.5)
            else:
                leg.planted = False
                leg.step_to = None
                # dangling legs: spread down and out, lagging behind the motion
                dx = leg.side * (8 + 5 * (3 - leg.rank))
                dy = 6 + 3 * leg.rank if self.anchor is None else -2 + 4 * leg.rank
                tx = hx + dx - self.vx * 0.02
                ty = hy + dy - self.vy * 0.02
                leg.foot[0] = lerp(leg.foot[0], tx, 0.35)
                leg.foot[1] = lerp(leg.foot[1], ty, 0.35)
            # never longer than the leg span
            ddx, ddy = leg.foot[0] - hx, leg.foot[1] - hy
            dd = math.hypot(ddx, ddy)
            if dd > LEGSPAN:
                leg.foot[0], leg.foot[1] = hx + ddx * LEGSPAN / dd, hy + ddy * LEGSPAN / dd

    def state(self):
        return 'grapple' if self.anchor else 'air' if not self.grounded else 'walk' if abs(self.vx) > 5 else 'idle'
