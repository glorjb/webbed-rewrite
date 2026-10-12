"""Skateboards (oSkateboard), from the game's data and lifted code where recovered.

Recovered (data.win object physics / oSkateboard_* / oPlayer_Step_0):
  * deck: sSkateboard (32 x 32, origin 16,16; deck pixels 0..31 x 13..15), density 1.5, friction 1.0, restitution
    0.1, linear damping 0.025, angular damping 1.25, bullet;
  * wheels: oSkateboardWheel circles (sSkateboardWheel, radius ~2.5 px) at board-local (-8, 3) and (7, 3), density 1,
    friction 0.5, restitution 0.15, joined by wheel joints (stiff suspension: frequency 60, damping 5);
  * ground_factor = how many wheels touch the ground (0, 0.5, 1);
  * the rider is the player standing on the deck; while riding, the player's own walking input is scaled by 0.125
    and the board is pushed with physics_apply_local_force(io.hm * 1.5 * 0.25 * ground_factor) (oSkateboard_Step_1
    L43-L49) plus xoff/yoff(io.hm * walkforce * 2, 0, board angle) = 10 N along the board when a wheel is down
    (oPlayer_Step_0 L1027-L1036); the player tilts with the board (ground_angle = board.image_angle);
  * jumping off adds the board's velocity and pushes the board with the reaction impulse (L1324-L1339): the pop.
DESKTOP / APPROX: rigid-body contact with impulses instead of Box2D (wheels roll freely, a little rolling
resistance); the kickflip trick (T in the air after an ollie) is not from the game.
"""
import math

from desktop import colliders as C
import webbed_model as m

H = 1.0 / 60.0
SOURCE = 'board'
DECK_HALF = 16.0                 # px
DECK_TOP = -3.0                  # board-local y of the deck surface
WHEELS = ((-8.0, 3.0), (7.0, 3.0))
WHEEL_R = 2.5
DECK_DENSITY, WHEEL_DENSITY = 1.5, 1.0
LIN_DAMP, ANG_DAMP = 0.025, 1.25
RESTITUTION = 0.1
ROLLING = 0.4                    # APPROX: px/s^2 rolling resistance
SKIN = 0.5                       # px: a wheel this close to a surface touches it (ground_factor, resting)
BOUNCE_MIN = 1.0 / m.M_PER_PX    # Box2D b2_velocityThreshold 1 m/s
PUSH_N = m.WALKFORCE * 2         # 10 N along the board (L1033-L1036)
LOCAL_PUSH = 1.5 * 0.25          # x io.hm x ground_factor N (oSkateboard_Step_1 L49)
RIDER_WALK = 0.125               # the rider's own walking input is scaled by this (L43)
KICKFLIP_DEG_S = 1080.0          # DESKTOP trick spin
MAX_RIDE_SPD = 8.0               # DESKTOP: px/step; the push stops above this (no recovered cap found)
RIDER_MASS = m.player_mass_kg()

_m2 = m.M_PER_PX ** 2
DECK_MASS = DECK_DENSITY * (32 * 3) * _m2
WHEEL_MASS = WHEEL_DENSITY * math.pi * WHEEL_R ** 2 * _m2
MASS = DECK_MASS + 2 * WHEEL_MASS                        # kg
INERTIA = DECK_MASS * (32 ** 2 + 3 ** 2) / 12 + 2 * WHEEL_MASS * (8 ** 2 + 3 ** 2)   # kg px^2


def rot(lx, ly, deg):
    """Board-local -> world offset (GML angles: counter-clockwise, y down)."""
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return lx * c + ly * s, -lx * s + ly * c


class Skateboard:
    _next = 1

    def __init__(self, x, y):
        self.id = Skateboard._next
        Skateboard._next += 1
        self.x, self.y = x, y
        self.angle = 0.0             # deg, GML (ccw, y down)
        self.vx = self.vy = 0.0      # px/s
        self.w = 0.0                 # deg/s
        self.wheel_rot = 0.0
        self.ground_factor = 0.0
        self.rider = None
        self.spin = 0.0              # remaining kickflip spin (deg)

    @property
    def key(self):
        return (SOURCE, '%d.deck' % self.id)

    def point_velocity(self, px, py):
        """Velocity (px/s) of the board point (px, py)."""
        wr = math.radians(self.w)
        rx, ry = px - self.x, py - self.y
        return self.vx + wr * ry, self.vy - wr * rx      # w is ccw with y down

    def deck_points(self):
        ax, ay = rot(-DECK_HALF, DECK_TOP, self.angle)
        bx, by = rot(DECK_HALF - 1, DECK_TOP, self.angle)
        return (self.x + ax, self.y + ay), (self.x + bx, self.y + by)

    def colliders(self):
        (ax, ay), (bx, by) = self.deck_points()
        if ax > bx:
            ax, ay, bx, by = bx, by, ax, ay
        return [C.platform('%d.deck' % self.id, SOURCE, ax, ay, bx, by, meta={'board': self.id})]

    # ------------------------------------------------------------------ physics
    def apply_impulse(self, jx, jy, px, py):
        """Impulse (kg px/s) at world point (px, py)."""
        self.vx += jx / MASS
        self.vy += jy / MASS
        rx, ry = px - self.x, py - self.y
        torque = -(rx * jy - ry * jx)                      # ccw positive with y down
        self.w += math.degrees(torque / INERTIA)

    def apply_force(self, fx, fy, px=None, py=None, h=H):
        """Force (N) for one step; at the centre unless a point is given."""
        k = h / m.M_PER_PX                                  # N -> kg px/s over one step
        if px is None:
            self.vx += fx / MASS * k
            self.vy += fy / MASS * k
        else:
            self.apply_impulse(fx * k, fy * k, px, py)

    def step(self, world, push_hm=0.0):
        g = m.GRAVITY_MPS2[1] / m.M_PER_PX
        if self.rider is not None and self.ground_factor > 0 and push_hm:
            dx, dy = rot(1.0, 0.0, self.angle)              # along the board (local +x)
            along = (self.vx * dx + self.vy * dy) / m.ROOM_SPEED
            if along * push_hm < MAX_RIDE_SPD:               # DESKTOP top speed
                f = (PUSH_N * push_hm + LOCAL_PUSH * push_hm * self.ground_factor) * MASS / (MASS + RIDER_MASS)
                self.apply_force(dx * f, dy * f)            # the rider's mass moves with the board
        pull = getattr(world, 'web_pull', {}).get('board:%d' % self.id)
        if pull:
            self.apply_force(pull[0], pull[1])
        self.vy += g * H
        damp = 1.0 / (1.0 + H * LIN_DAMP)
        self.vx *= damp
        self.vy *= damp
        self.w *= 1.0 / (1.0 + H * ANG_DAMP)
        if self.spin > 0:                                   # DESKTOP kickflip
            d = min(self.spin, KICKFLIP_DEG_S * H)
            self.angle += d
            self.spin -= d
            if self.spin <= 0:
                self.angle = round(self.angle / 360.0) * 360.0
        self.x += self.vx * H
        self.y += self.vy * H
        self.angle += self.w * H
        touching = 0
        for _ in range(0 if self.spin > 0 else 2):          # mid-trick: the board flips freely
            touching = 0
            for lx, ly in WHEELS:
                ox, oy = rot(lx, ly, self.angle)
                cx, cy = self.x + ox, self.y + oy
                hit = self._wheel_contact(world, cx, cy)
                if hit is None:
                    continue
                nx, ny, pen = hit
                touching += 1
                px, py = cx - nx * WHEEL_R, cy - ny * WHEEL_R
                if pen > 0:                                  # positional correction at the contact point
                    rx, ry = px - self.x, py - self.y        # (translation + rotation, like Box2D's solver)
                    rn = ry * nx - rx * ny
                    lam = 0.8 * pen / (1 / MASS + rn * rn / INERTIA)
                    self.x += nx * lam / MASS
                    self.y += ny * lam / MASS
                    self.angle += math.degrees(rn * lam / INERTIA)
                    ox, oy = rot(lx, ly, self.angle)
                    cx, cy = self.x + ox, self.y + oy
                    px, py = cx - nx * WHEEL_R, cy - ny * WHEEL_R
                vpx, vpy = self.point_velocity(px, py)
                vn = vpx * nx + vpy * ny
                if vn < 0:
                    rx, ry = px - self.x, py - self.y
                    rn = rx * ny - ry * nx
                    e = RESTITUTION if -vn > BOUNCE_MIN else 0.0      # Box2D velocity threshold
                    j = -(1 + e) * vn / (1 / MASS + rn * rn / INERTIA)
                    self.apply_impulse(j * nx, j * ny, px, py)
                tx, ty = -ny, nx                             # rolling resistance along the surface
                vt = self.vx * tx + self.vy * ty
                self.vx -= tx * math.copysign(min(abs(vt), ROLLING * H), vt)
                self.vy -= ty * math.copysign(min(abs(vt), ROLLING * H), vt)
        self.ground_factor = touching * 0.5                  # ground_factor (recovered: average of the wheels)
        if touching == 2:                                    # settle onto the surface: no endless rocking
            self.w *= 0.8
        self.wheel_rot -= math.degrees((self.vx * math.cos(math.radians(self.angle))
                                        - self.vy * math.sin(math.radians(self.angle))) * H / WHEEL_R)
        if not world.inside_room(self.x, self.y):
            w = world.work_of(self.x, self.y)
            self.x = min(max(self.x, w[0] + DECK_HALF), w[2] - DECK_HALF)
            self.y = min(max(self.y, w[1] + 4), w[3] - 6)
            self.vx = self.vy = 0.0

    def _wheel_contact(self, world, cx, cy):
        """(nx, ny, penetration) of the wheel circle against surfaces (platforms from above, room edges)."""
        best = None
        for c in world.near(cx, cy, WHEEL_R + 4):
            if c.kind != 'platform' or c.source == SOURCE:
                continue
            x1, y1, x2, y2 = c.geom
            ex, ey = x2 - x1, y2 - y1
            L = math.hypot(ex, ey)
            if L < 1e-9:
                continue
            nx, ny = ey / L, -ex / L                         # upward normal
            u = ((cx - x1) * ex + (cy - y1) * ey) / (L * L)
            if u < 0 or u > 1:
                continue
            s = (cx - x1) * nx + (cy - y1) * ny
            if -WHEEL_R < s < WHEEL_R + SKIN:
                pen = WHEEL_R - s
                if best is None or pen > best[2]:
                    best = (nx, ny, pen)
        wk = world.work_of(cx, cy)
        if cy + WHEEL_R + SKIN > wk[3] and not world.inside_room(cx, wk[3] + WHEEL_R + 1):
            pen = cy + WHEEL_R - wk[3]
            if best is None or pen > best[2]:
                best = (0.0, -1.0, pen)
        for edge, n in ((wk[0], 1.0), (wk[2], -1.0)):
            d = (cx - edge) * n
            if d < WHEEL_R and not world.inside_room(edge - n * (WHEEL_R + 1), cy):
                pen = WHEEL_R - d
                if best is None or pen > best[2]:
                    best = (n, 0.0, pen)
        return best
