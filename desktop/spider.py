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
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'sim'))
import webbed_model as m   # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

H = 1.0 / m.ROOM_SPEED
R = 11.0                                   # player circle radius px (RECOVERED)
MASS = m.player_mass_kg()                  # VALIDATED via drag / free fall
G_PXPS2 = m.GRAVITY_MPS2[1] / m.M_PER_PX   # 333.3 px/s^2 (VALIDATED)
JUMP_PXPS = m.JUMP_POWER * m.ROOM_SPEED    # 4 px/step (VALIDATED)
COYOTE = 5                                 # frames (RECOVERED)
RESTITUTION = m.PLAYER_RESTITUTION         # 0.15 (VALIDATED head bump)
BOX2D_BOUNCE_MIN = 1.0 / m.M_PER_PX        # Box2D b2_velocityThreshold 1 m/s: slower contacts do not bounce
AIR_CONTROL_N = m.WALKFORCE / 4           # 1.25 N: oPlayer_Step_0 L1276-L1282, !landed and no parachute:
                                           # physics_apply_force(com, io.hm * walkforce / 4, 0) (RECOVERED, Medium:
                                           # branch structure partly garbled; magnitude not validated in motion)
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
        self.down = False             # DESKTOP: hold to drop through one-way platforms
        self.weave = False            # hold to weave a permanent web (desktop/webs.py)
        self.vm = 0                   # -1 up / +1 down (climbing strands)
        self.trick = False            # T: kickflip the board just ollied off (DESKTOP)
        self.grapple = False
        self.laser = False            # hold to fire laser eyes (cuts woven strands)
        self.aim = (0.0, 0.0)


from desktop.colliders import World, resolve_circle  # noqa: E402,F401  (re-exported)
from desktop.laser import Lasers  # noqa: E402
from desktop.particles import MIN_DV, WEB_HIT, Sparks  # noqa: E402
from desktop.webs import STEP_PLUCK as WEB_STEP_PLUCK  # noqa: E402


class Leg:
    def __init__(self, side, rank):
        self.side, self.rank = side, rank          # side -1 left / +1 right, rank 0 (front) .. 3
        # the game's leg index i (draw_spider L490-L493): one side 0..3 runs abdomen -> head, the other 4..7 head ->
        # abdomen; head_lerp places the hip along the body, i mod 2 is the gait group
        self.index = 3 - rank if side < 0 else 4 + rank
        self.head_lerp = 1.0 - 0.25 * rank
        self.group = self.index % 2
        self.foot = [0.0, 0.0]
        self.planted = False
        self.up = False                            # feet[i][4]: lifted, travelling to its target
        self.on = None                             # (collider key, dx, dy): planted foot rides that surface
        self.step_from = None
        self.step_to = None
        self.step_t = 0.0


class Spider:
    def __init__(self, world, x=None, y=None, weaver=None):
        from desktop.webs import Weaver
        self.world = world
        self.weaver = weaver or Weaver()
        sx, sy = world.spawn_point(R)
        self.x = sx if x is None else x
        self.y = sy if y is None else y
        self.vx = self.vy = 0.0
        self.grounded = False
        self.ground_id = None       # collider key (source, id) or 'floor' / 'wall' / 'ceiling'
        self.coyote = 0
        self.facing = 1
        self.tilt = 0.0
        self.frame = 0
        self.shot = None            # dict(x, y, gh, gv, travelled)
        self.anchor = None          # (gx, gy)
        self.anchor_end = None      # desktop.webs.End the grapple hangs on (follows windows, pages, scrolling)
        self.grapple_was = False
        self.shoot_anim = 0
        self.inside = set()         # boxes that contained the centre (ignored until left)
        self.drop = 0               # frames left of dropping through one-way platforms
        self.land_speed = 0.0       # downward speed (px/s) of the last landing, for one frame (plucks webs)
        self.cling = None           # key of the steep strand the spider is climbing (web walking on any angle)
        self.riding = None          # Skateboard the spider rides (riding_skateboard)
        self.ride_u = 0.0           # rider position along the deck (board-local x)
        self.ollied = None          # (board, frames left) after an ollie: the trick window
        self.cling_cd = 0           # frames before it can grab a strand again (after jumping off)
        self.web_t = None           # where along the strand it stands (0..1) while web walking
        self.web_v = 0.0            # speed along the strand (px/s, + toward its second end)
        self.web_side = 1           # which side of the strand it stands on (+1 along perp(), -1 opposite)
        self.web_tilt = 0.0         # body angle that stands upright on the strand
        self.forces = {}            # last step's force components (N), for tests and the debug view
        self.legs = [Leg(s, k) for k in range(4) for s in (-1, 1)]
        self.walk_phase = 0.0
        self.aim = (self.x, self.y - 50)
        self.local = world.near(self.x, self.y, LEGSPAN + 40)
        self.feet_up = -1
        self.footsteps = []           # (x, y, speed) of feet that landed this step: footstep sounds, particles
        self.fired = False            # a web was shot this step (web shot sound)
        self.impact = 0.0             # check_impact's dv = |v_prev| - |v| of this step's collisions, px/frame
        self.impact_at = None         # contact point of the last collision this step
        self.impact_key = None        # what it hit (collider key, or 'floor' / 'wall' / 'ceiling')
        self.sparks = Sparks()        # sparks off metal surfaces (desktop/particles.py)
        self.lasers = Lasers()        # laser eye shots and their impacts (desktop/laser.py)
        self.lasered = False          # a laser was fired this step (sound)
        self.recoil = None            # laser recoil force (N) for this step
        for leg in self.legs:
            leg.foot = list(self.ground_target(leg))
            leg.planted = True

    # ------------------------------------------------------------------ geometry
    def body_points(self):
        """(abx, aby, headx, heady): abdomen and head centres. Offsets APPROX (the breathing / speed terms of
        draw_spider L80-L96 are not recovered yet)."""
        c, s = math.cos(math.radians(self.tilt)), math.sin(math.radians(self.tilt))

        def rot(dx, dy):
            return self.x + dx * c + dy * s, self.y - dx * s + dy * c
        ab = rot(-self.facing * 3, -6)
        hd = rot(self.facing * 1.5, -5)
        return ab[0], ab[1], hd[0], hd[1]

    def hip(self, leg):
        """draw_spider L495-L496 (RECOVERED): lerp(abdomen, head, head_lerp) + xoff/yoff(0, 3, tilt)."""
        abx, aby, hx, hy = self.body_points()
        s, c = math.sin(math.radians(self.tilt)), math.cos(math.radians(self.tilt))
        return lerp(abx, hx, leg.head_lerp) + 3 * s, lerp(aby, hy, leg.head_lerp) + 3 * c

    def rest_x(self, leg):
        """APPROX reach from the leg's own hip: front legs furthest (as map_range(i, 4, 7, 3, 0) on L504 orders
        them), short enough that a planted foot can trail 8 px before the leg (legspan 30) is fully stretched."""
        return self.hip(leg)[0] + leg.side * (6 + 4.5 * (3 - leg.rank))

    def rest_foot(self, leg):
        hx, hy = self.hip(leg)
        x = self.rest_x(leg)
        for k in range(12):                       # foot over an edge: pull it in until it finds the surface
            fx = lerp(x, self.x, k / 11.0)
            s = self.world.surface_below(fx, hy - 2, R + 8, self.local)
            if s:
                return fx, s[0]
        return x, self.y + R

    def eyes(self):
        """Where laser shots start: the head sprite's centre as drawn (APPROX: the game's sx, sy come from
        draw_spider L1011-L1015, not decoded)."""
        t = math.radians(self.draw_tilt())
        dx, dy = self.facing * 1.5, -5.0
        return self.x + dx * math.cos(t) + dy * math.sin(t), self.y - dx * math.sin(t) + dy * math.cos(t)

    def spinneret(self):
        return self.x, self.y - 4              # APPROX (live W1: sx, sy ~ (-1, -4) from the body centre)

    # ------------------------------------------------------------------ simulation
    def follow_world(self):
        """DESKTOP: colliders move between frames (dragged windows, scrolled pages); carry the spider and the web
        anchor along; let go when the collider disappears."""
        mv = self.world.moved
        if self.grounded and self.ground_id in mv:
            dx, dy = mv[self.ground_id]
            self.x += dx
            self.y += dy
            for leg in self.legs:
                leg.foot[0] += dx
                leg.foot[1] += dy
        elif self.grounded and isinstance(self.ground_id, tuple) and self.world.get(self.ground_id) is None:
            self.grounded, self.ground_id = False, None           # the element it stood on is gone: fall
        if self.anchor_end is not None:
            if not self.anchor_end.update(self.world):           # window closed / page gone: let go
                self.anchor = self.anchor_end = None
                self.shot = None
            else:
                self.anchor = (self.anchor_end.x, self.anchor_end.y)
        self.world.moved = {}

    def compose_forces(self, inp):
        """All forces of this step (N). Never exclusive: movement input acts while a shot flies and while attached;
        the grapple pull, drag and gravity always act. Returns {name: (fx, fy)} (gravity and drag as m * a)."""
        f = {}
        web = self.world.get(self.ground_id) if self.grounded and isinstance(self.ground_id, tuple)             and self.ground_id[0] == 'webs' else None
        if web is not None:
            f['webwalk'] = self.webwalk_force(web, inp)
            f['web_cling'] = (0.0, -MASS * m.GRAVITY_MPS2[1])                    # L1192 (RECOVERED, Medium)
        elif self.grounded:
            f['walk'] = (m.walk_level_force_n(self.vx / m.ROOM_SPEED, inp.hm), 0.0)   # VALIDATED (level ground)
        elif inp.hm:
            f['air_steer'] = (inp.hm * AIR_CONTROL_N, 0.0)                         # RECOVERED (L1282)
        if self.anchor is not None:
            gx, gy = self.anchor
            d = m.player_bbox_distance(self.x, self.y, 0.0, gx, gy)                # VALIDATED (W1)
            f['grapple'] = m.grapple_pull_force(d, self.vx / m.ROOM_SPEED, self.vy / m.ROOM_SPEED,
                                                m.point_direction(self.x, self.y, gx, gy), m.PULL_POWER, MASS)
        dax, day = m.player_air_drag_accel_pxps2(self.vx, self.vy)                 # VALIDATED (M3, W1)
        f['drag'] = (MASS * dax * m.M_PER_PX, MASS * day * m.M_PER_PX)
        f['gravity'] = (0.0, MASS * m.GRAVITY_MPS2[1])
        if self.recoil is not None:
            f['recoil'] = self.recoil                                              # oPlayer_Step_0 L1459-L1462
        return f

    def webwalk_force(self, web, inp):
        """Web walking (oPlayer_Step_0 L1286, RECOVERED structure): a force of webwalk_force (6 N) toward the
        velocity error, target webwalk_spd (3 px/step) along the strand in the input direction. APPROX: the force
        is scaled down when the error is smaller than one step's change (the game's sign checks at L1288/L1291
        prevent overshoot; their exact form is not decoded)."""
        g = web.geom
        L = math.hypot(g[2] - g[0], g[3] - g[1]) or 1.0
        ux, uy = (g[2] - g[0]) / L, (g[3] - g[1]) / L
        tvx, tvy = m.WEBWALK_SPD * inp.hm * ux, m.WEBWALK_SPD * inp.hm * uy
        ex, ey = tvx - self.vx / m.ROOM_SPEED, tvy - self.vy / m.ROOM_SPEED
        e = math.hypot(ex, ey)
        if e < 1e-6:
            return 0.0, 0.0
        dv_step = m.WEBWALK_FORCE / MASS / m.M_PER_PX / 3600.0        # px/step change per step at full force
        k = m.WEBWALK_FORCE * min(1.0, e / dv_step)
        return k * ex / e, k * ey / e

    def step(self, inp):
        self.frame += 1
        self.aim = inp.aim
        self.fired = False
        self.impact_at = self.impact_key = None
        self.impact = 0.0
        self.sparks.step()
        self.recoil = self.lasers.trigger(self, inp)
        self.lasered = self.recoil is not None
        self.follow_world()
        self.local = [c for c in self.world.near(self.x, self.y, LEGSPAN + 40) if c.source != 'webs']
        on = self.world.get(self.ground_id) if isinstance(self.ground_id, tuple) else None
        if inp.down and self.grounded and on is not None and on.kind == 'platform':
            self.drop = 12                                       # DESKTOP: drop through a one-way platform
        # jump: VALIDATED velocity; allowed with a web out (movement and grappling are not exclusive)
        if inp.jump_pressed and self.cling is None and (self.grounded or self.coyote > 0):
            if self.grounded:                                    # L1323: the kick-off hits the ground, away from the jump
                self.sparks.hit(self.ground_id, self.x, self.y + R, 270.0, JUMP_PXPS / m.ROOM_SPEED)
            self.vy = -JUMP_PXPS
            self.grounded = False
            self.coyote = 0
        self.update_grapple(inp)
        self.lasers.step(self.weaver, self.world)           # before the web simulation: cut nodes get the shot's push
        self.weaver.step(self, inp, self.world)
        if self.riding is not None:
            self.ride(inp)
            self.animate()
            return
        if self.ollied is not None:
            board, left = self.ollied
            if inp.trick and board.spin <= 0 and not self.grounded:
                board.spin = 360.0                          # DESKTOP kickflip: the board comes up with the rider
                board.x, board.y = self.x, self.y + R + 4    # and spins once under its feet
                board.vx, board.vy, board.w = self.vx, self.vy, 0.0
                self.ollied = None
            if self.ollied is not None:
                self.ollied = (board, left - 1) if left > 1 else None
        if self.cling_cd > 0:
            self.cling_cd -= 1
        if self.cling is None and not self.grounded and self.cling_cd == 0:
            self.grab_strand()
        if self.cling is not None:
            self.climb(inp)
            self.animate()
            return
        self.forces = self.compose_forces(inp)
        fx = sum(v[0] for v in self.forces.values())
        fy = sum(v[1] for v in self.forces.values())
        self.vx += fx / MASS / m.M_PER_PX * H                    # Box2D semi-implicit Euler (VALIDATED)
        self.vy += fy / MASS / m.M_PER_PX * H
        if self.grounded and inp.hm == 0 and abs(self.vx) < 1e-3:
            self.vx = 0.0
        prev = (self.x, self.y)
        self.x += self.vx * H
        self.y += self.vy * H
        self.swing_rope(inp)
        was_grounded = self.grounded
        vy_before = self.vy
        speed_before = math.hypot(self.vx, self.vy)
        dir_before = m.point_direction(0, 0, self.vx, self.vy)
        self.grounded, self.ground_id = False, None
        self.collide(prev)
        self.impact = (speed_before - math.hypot(self.vx, self.vy)) / m.ROOM_SPEED   # check_impact L5 (px/frame)
        if abs(self.impact) > MIN_DV and self.impact_at is not None:                 # check_impact L25-L29
            self.sparks.hit(self.impact_key, *self.impact_at, dir_before, abs(self.impact))
        self.land_speed = max(0.0, vy_before) if self.grounded and not was_grounded else 0.0
        if self.drop > 0:
            self.drop -= 1
        if self.grounded and isinstance(self.ground_id, tuple) and self.ground_id[0] == 'board':
            board = next((b for b in getattr(self.world, 'boards', []) if b.key == self.ground_id), None)
            if board is not None and board.rider is None:
                self.mount(board)
        if was_grounded and not self.grounded:
            self.coyote = COYOTE
        elif self.coyote > 0:
            self.coyote -= 1
        if inp.hm:
            self.facing = 1 if inp.hm > 0 else -1
        self.animate()

    def swing_rope(self, inp):
        """Holding the weave strand after its first point attached, the spider hangs on it like a rope (the game's
        weave only pulls once the spider is beyond the strand's length: oPlayer_Step_0 L659-L666): it cannot get
        farther than the rope's length, so it swings; A / D pump with the air steering, W / S reel in / out."""
        wv = self.weaver
        if wv.rope is None or wv.a is None:
            return
        if inp.vm and not self.grounded:
            from desktop.webs import MIN_ROPE, REEL_SPD
            wv.rope = max(MIN_ROPE, wv.rope + inp.vm * REEL_SPD)
        ax, ay = wv.a.x, wv.a.y
        dx, dy = self.x - ax, self.y - ay
        d = math.hypot(dx, dy)
        if d <= wv.rope or d < 1e-6:
            return
        ux, uy = dx / d, dy / d
        self.x, self.y = ax + ux * wv.rope, ay + uy * wv.rope   # inextensible rope
        vr = self.vx * ux + self.vy * uy
        if vr > 0:
            self.vx -= vr * ux
            self.vy -= vr * uy

    # ------------------------------------------------------------------ skateboard (riding_skateboard)
    def mount(self, board):
        from desktop.skateboard import rot
        self.riding = board
        board.rider = self
        dx, dy = self.x - board.x, self.y - board.y
        c, s = math.cos(math.radians(board.angle)), math.sin(math.radians(board.angle))
        self.ride_u = max(-5.0, min(5.0, dx * c - dy * s))      # stand between the wheels (-8 .. 7)

    def dismount(self):
        if self.riding is not None:
            self.riding.rider = None
        self.riding = None

    def ride(self, inp):
        """Riding: the spider stands on the deck (tilting with the board, ground_angle = board angle); its own
        walking is scaled by 0.125 (RECOVERED); the board does the moving (Skateboard.step gets the input).
        Jumping off adds the board's velocity, and the board takes the reaction impulse under the rider's feet
        (L1324-L1339): an ollie."""
        from desktop.skateboard import rot, RIDER_WALK, DECK_TOP, DECK_HALF
        b = self.riding
        if self.anchor is not None:                     # grapple while riding: the board is towed
            gx, gy = self.anchor
            d = m.player_bbox_distance(self.x, self.y, 0.0, gx, gy)
            fx, fy = m.grapple_pull_force(d, self.vx / m.ROOM_SPEED, self.vy / m.ROOM_SPEED,
                                          m.point_direction(self.x, self.y, gx, gy), m.PULL_POWER, MASS)
            b.apply_force(fx, fy)
            self.forces = {'grapple': (fx, fy)}
        # the rider stands still on the deck: its scaled walking (x RIDER_WALK) only nudges, the board moves
        if abs(self.ride_u) > DECK_HALF + 2 or abs(((b.angle + 180) % 360) - 180) > 70:
            self.dismount()                                 # walked off the end / board tipped over
            self.grounded = False
            return
        ox, oy = rot(self.ride_u, DECK_TOP - R, b.angle)
        self.x, self.y = b.x + ox, b.y + oy
        self.vx, self.vy = b.point_velocity(self.x, self.y)
        self.tilt = -b.angle if abs(b.angle) < 90 else self.tilt
        self.grounded, self.ground_id = True, b.key
        if inp.hm:
            self.facing = 1 if inp.hm > 0 else -1
        if inp.jump_pressed:
            nx, ny = rot(0.0, -1.0, b.angle)                 # off the deck, along its normal
            jx, jy = nx * JUMP_PXPS + inp.hm * 40.0, ny * JUMP_PXPS
            self.vx += jx
            self.vy += jy
            b.apply_impulse(-jx * MASS, -jy * MASS, self.x, self.y + R)   # reaction: rider mass x dv
            self.dismount()
            self.grounded = False
            self.ollied = (b, 30)
            self.coyote = 0

    # ------------------------------------------------------------------ climbing strands (web walking, any angle)
    def _strands(self):
        return list(self.world.sources.get('webs', {}).values())

    def _nearest_strand(self, x, y, reach, exclude=None):
        best = None
        for c in self._strands():
            if c.key == exclude:
                continue
            g = c.geom
            ex, ey = g[2] - g[0], g[3] - g[1]
            L2 = ex * ex + ey * ey or 1e-9
            u = max(0.0, min(1.0, ((x - g[0]) * ex + (y - g[1]) * ey) / L2))
            d = math.hypot(g[0] + ex * u - x, g[1] + ey * u - y)
            if d <= reach and (best is None or d < best[0]):
                best = (d, c, u)
        return best

    def grab_strand(self):
        """In the air, touching any strand grabs it (web walking: the strand becomes the floor, at any angle, on the
        side the spider came from). The landing plucks the strand and presses a little bounce into it."""
        hit = self._nearest_strand(self.x, self.y, R + 1)
        if hit is None:
            return False
        st = self.weaver.strand_by_key(hit[1].key)
        if st is None or st.fade:
            return False
        ux, uy = st.unit()
        px, py = -uy, ux
        side = (self.x - st.a.x) * px + (self.y - st.a.y) * py
        if abs(side) < 1e-6:                              # exactly on the line: the side it came from
            side = -(self.vx * px + self.vy * py)
        self.web_side = 1 if side >= 0 else -1
        nx, ny = px * self.web_side, py * self.web_side
        into = -(self.vx * nx + self.vy * ny)             # speed into the strand (px/s)
        self.web_v = self.vx * ux + self.vy * uy
        self.cling = hit[1].key
        self.web_t = st.proj(self.x, self.y)
        if into > 0:
            st.dip_t = self.web_t
            st.dip_v -= min(into / m.ROOM_SPEED, 3.0) * 0.5 * self.web_side   # DESKTOP: a small landing bounce
            self.weaver.pluck_key(self.cling, min(into / m.ROOM_SPEED / 8.0, 0.5) * random.choice((-1, 1)))
        self.place_on_web(st)
        return True

    def web_normal(self, st):
        ux, uy = st.unit()
        return -uy * self.web_side, ux * self.web_side

    def place_on_web(self, st):
        """Stand on the strand: feet on it, the body R off it on its side, upright away from it."""
        cx, cy = st.point(self.web_t)
        nx, ny = self.web_normal(st)
        self.x, self.y = cx + nx * R, cy + ny * R
        ux, uy = st.unit()
        self.vx, self.vy = self.web_v * ux, self.web_v * uy
        self.grounded, self.ground_id = True, self.cling
        self.web_tilt = math.degrees(math.atan2(-nx, -ny))    # body up = the strand's normal

    def let_go(self, vx, vy, cooldown=15):
        self.cling = None
        self.web_t = None
        self.cling_cd = cooldown
        self.grounded, self.ground_id = False, None
        self.vx, self.vy = vx, vy

    def climb(self, inp):
        """Web walking on a strand at any angle (oPlayer_Step_0 L1286: a force of webwalk_force toward webwalk_spd
        along the web in the input direction; gravity cancelled, L1192). At a junction it carries on onto the
        strand that best follows its way; at a free end it steps off. Space jumps off away from the strand (within
        45 degrees of the input, like jump_direction); S lets go of a strand that is not steep."""
        st = self.weaver.strand_by_key(self.cling)
        if st is None or st.fade:                         # split / replaced: take the strand now under the feet
            hit = self._nearest_strand(self.x, self.y, R + 2)
            st = self.weaver.strand_by_key(hit[1].key) if hit else None
            if st is None or st.fade:
                self.let_go(self.vx, self.vy, 0)
                return
            self.cling = hit[1].key
            self.web_t = st.proj(self.x, self.y)
        ux, uy = st.unit()
        nx, ny = self.web_normal(st)
        L = st.current() or 1e-9
        if inp.jump_pressed:
            cx, cy = st.point(self.web_t)
            self.weaver.jump_pluck(self.cling, cx, cy)
            ang = math.atan2(ny, nx)
            if inp.hm or inp.vm:
                want = math.atan2(inp.vm, inp.hm)
                d = (want - ang + math.pi) % (2 * math.pi) - math.pi
                ang += max(-math.pi / 4, min(math.pi / 4, d))
            self.let_go(self.web_v * ux + JUMP_PXPS * math.cos(ang), self.web_v * uy + JUMP_PXPS * math.sin(ang))
            return
        if inp.down and abs(uy) < 0.5:                    # S on a shallow strand: drop off it
            self.let_go(self.web_v * ux, self.web_v * uy)
            return
        along = inp.hm * ux + inp.vm * uy
        target = m.WEBWALK_SPD * m.ROOM_SPEED * (1 if along > 0.2 else -1 if along < -0.2 else 0)
        dv = m.WEBWALK_FORCE / MASS / m.M_PER_PX * H      # px/s per step at full webwalk force
        self.web_v += max(-dv, min(dv, target - self.web_v))
        t2 = self.web_t + self.web_v * H / L
        if t2 < 0 or t2 > 1:                              # at the strand's end: carry on along a connected strand
            end = st.a if t2 < 0 else st.b
            way = (ux, uy) if self.web_v > 0 else (-ux, -uy)
            best = None
            for other in self.weaver.strands:
                if other is st or other.fade or end not in (other.a, other.b):
                    continue
                far = other.b if other.a is end else other.a
                ox, oy = far.x - end.x, far.y - end.y
                ol = math.hypot(ox, oy) or 1e-9
                score = (ox * way[0] + oy * way[1]) / ol
                if inp.hm or inp.vm:
                    score += (ox * inp.hm + oy * inp.vm) / ol
                if best is None or score > best[0]:
                    best = (score, other)
            if best is None:                              # a free end: step off it
                self.let_go(self.web_v * ux, self.web_v * uy, 10)
                return
            nxt = best[1]
            nux, nuy = nxt.unit()
            speed = abs(self.web_v)
            self.web_v = speed if nxt.a is end else -speed
            self.web_t = 0.0 if nxt.a is end else 1.0
            npx, npy = -nuy, nux                          # keep the body on the same side
            self.web_side = 1 if npx * nx + npy * ny >= 0 else -1
            self.cling = (self.cling[0], 's%d' % nxt.id)
            st = nxt
        else:
            self.web_t = t2
        if inp.hm:
            self.facing = 1 if inp.hm > 0 else -1
        self.place_on_web(st)

    def contact(self, nx, ny, ident):
        """Resolve velocity against a contact normal (restitution VALIDATED, bounce threshold Box2D)."""
        vn = self.vx * nx + self.vy * ny
        if vn < 0:
            self.impact_at, self.impact_key = (self.x - nx * R, self.y - ny * R), ident
            e = RESTITUTION if -vn > BOX2D_BOUNCE_MIN else 0.0
            self.vx -= (1 + e) * vn * nx
            self.vy -= (1 + e) * vn * ny
        if ny < -0.7:
            self.grounded, self.ground_id = True, ident

    def collide(self, prev):
        w = self.world
        for _ in range(2):
            resolve_circle(self, R, self.local, self.inside, prev, drop_through=self.drop > 0)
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
        self.inside = {k for k in self.inside if w.get(k) is not None}

    def update_grapple(self, inp):
        pressed = inp.grapple and not self.grapple_was
        self.grapple_was = inp.grapple
        if not inp.grapple:                         # release on button up (VALIDATED W1)
            self.shot = None
            self.anchor = self.anchor_end = None
            return
        if pressed and self.shot is None and self.anchor is None:
            sx, sy = self.spinneret()
            d = m.point_direction(sx, sy, inp.aim[0], inp.aim[1])
            self.shot = {'x': sx, 'y': sy, 'gh': m.lengthdir_x(SHOT_SPEED, d), 'gv': m.lengthdir_y(SHOT_SPEED, d),
                         'travelled': 0.0}          # launch VALIDATED (W1)
            self.shoot_anim = SHOOT_TIME
            self.fired = True
        s = self.shot
        if s is not None and self.anchor is None:
            nx, ny = s['x'] + s['gh'], s['y'] + s['gv']
            own = (self.riding.key,) if self.riding is not None else ()     # never the board under the feet
            hit = self.world.raycast(s['x'], s['y'], nx, ny, skip=own)
            if hit:
                hx, hy, key = hit
                self.anchor = (hx, hy)              # attach; retract set: pull (VALIDATED W1)
                from desktop.webs import End, SOURCE, StrandPoint
                st = self.weaver.strand_by_key(key) if isinstance(key, tuple) and key[0] == SOURCE else None
                if st is not None:                  # onto a web: hold a point on it (no node, no added mass)
                    self.anchor_end = StrandPoint(self.weaver, st, st.proj(hx, hy))
                else:
                    self.anchor_end = End(hx, hy, key, self.world)
                    self.sparks.hit(key, hx, hy, m.point_direction(0, 0, s['gh'], s['gv']), WEB_HIT)     # L536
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
        if self.cling is not None:
            target_tilt = self.web_tilt                                   # stand upright on the strand
        else:
            target_tilt = 0.0 if self.grounded else clamp(-self.vx * 0.08, -25, 25)
        d = (target_tilt - self.tilt + 180.0) % 360.0 - 180.0             # the short way round (rlerp)
        self.tilt = (self.tilt + d * 0.2 + 180.0) % 360.0 - 180.0         # tilt_acc 0.2 (RECOVERED), target APPROX
        v = self.vx / m.ROOM_SPEED
        self.walk_phase += abs(v) * 0.35
        self.footsteps = []
        for leg in self.legs:
            hx, hy = self.hip(leg)
            if self.grounded:
                self.ground_foot(leg)
            else:
                leg.planted = False
                leg.up = True
                leg.on = None
                leg.step_to = None
                dx = leg.side * (8 + 5 * (3 - leg.rank))
                dy = 6 + 3 * leg.rank if self.anchor is None else -2 + 4 * leg.rank
                tx = hx + dx - self.vx * 0.02
                ty = hy + dy - self.vy * 0.02
                leg.foot[0] = lerp(leg.foot[0], tx, 0.35)
                leg.foot[1] = lerp(leg.foot[1], ty, 0.35)
            ddx, ddy = leg.foot[0] - hx, leg.foot[1] - hy
            dd = math.hypot(ddx, ddy)
            if dd > LEGSPAN:                                              # min(legspan, dist) (L811)
                leg.foot[0], leg.foot[1] = hx + ddx * LEGSPAN / dd, hy + ddy * LEGSPAN / dd
                if leg.on is not None:
                    o = self._surface_origin(leg.on[0])
                    if o is not None:
                        leg.on = (leg.on[0], leg.foot[0] - o[0], leg.foot[1] - o[1])
        if self.cling is not None:                                        # web feet stay on the (bending) strand
            st = self.weaver.strand_by_key(self.cling)
            if st is not None:
                for leg in self.legs:
                    if not leg.up:
                        leg.foot[0], leg.foot[1] = st.point(st.proj(*leg.foot))
        # feet_up (L864-L869): the gait group of a lifted foot among legs 0..3, else -1
        self.feet_up = -1
        for leg in self.legs:
            if leg.index < 4 and leg.up:
                self.feet_up = leg.group

    # ground walking: draw_spider foot_mode 0 (case at 0x5a16af, source lines L518-L625; RECOVERED except where noted)
    STEP_DIST = 8          # a planted foot steps when its target is further than this
    FORCE_STEP_DIST = 32   # ... and always beyond this, whatever the other feet do
    LIFT = 8               # a stepping foot first rises this far off the surface (xoff(0, 8, ground_angle))
    LAND_DIST = 5          # a travelling foot within this of its target lands

    def ground_target(self, leg):
        """Where the foot rests: rest_foot (APPROX reach; the game's per-leg reach local_378 is computed from legspan
        and map_range(i, 4, 7, 3, 0) on L499-L504, operands not fully recovered) nudged by
        xoff(sign(reach) * -1.5, 1, ground_angle)."""
        if self.cling is not None:
            st = self.weaver.strand_by_key(self.cling)
            if st is not None:
                hx, hy = self.hip(leg)
                c, s = math.cos(math.radians(self.tilt)), math.sin(math.radians(self.tilt))
                reach = leg.side * (6 + 4.5 * (3 - leg.rank)) - 1.5 * leg.side
                return st.point(st.proj(hx + reach * c, hy - reach * s))
        fx, fy = self.rest_foot(leg)
        return fx - 1.5 * leg.side, fy

    def _surface_origin(self, key):
        if key == 'floor' or key is None:
            return (0.0, 0.0)
        if isinstance(key, tuple) and key[0] == 'webs':
            return None                                   # web feet are re-set onto the strand each frame
        c = self.world.get(key) if isinstance(key, tuple) else None
        return c.origin() if c is not None else None

    def _surface_key(self, x, y):
        if self.cling is not None:
            return self.cling
        s = self.world.surface_below(x, y - 3, 6, self.local)
        return s[1] if s else None

    def ground_foot(self, leg):
        feet_up = getattr(self, 'feet_up', -1)
        tx, ty = self.ground_target(leg)
        if leg.on is None and not leg.up:                                 # planted (spawn, landing): find its surface
            key = self._surface_key(*leg.foot)
            o = self._surface_origin(key)
            if o is not None:
                leg.on = (key, leg.foot[0] - o[0], leg.foot[1] - o[1])
        if leg.on is not None and not leg.up:                             # planted: ride the surface it stands on
            o = self._surface_origin(leg.on[0])
            if o is None:
                leg.up = True                                             # the surface vanished
            else:
                leg.foot[0], leg.foot[1] = o[0] + leg.on[1], o[1] + leg.on[2]
        if leg.up:
            for k in (0.5, random.uniform(0.2, 0.5)):                     # L58-L59, then random_range(0.2, 0.5)
                leg.foot[0] = lerp(leg.foot[0], tx, k)                    # (L74-L79): two eases per frame
                leg.foot[1] = lerp(leg.foot[1], ty, k)
            leg.step_to = (tx, ty)
            if math.hypot(leg.foot[0] - tx, leg.foot[1] - ty) <= self.LAND_DIST:
                leg.foot[0], leg.foot[1] = tx, ty
                leg.up = False
                leg.planted = True
                leg.step_to = None
                key = self._surface_key(tx, ty)
                o = self._surface_origin(key)
                leg.on = (key, tx - o[0], ty - o[1]) if o is not None else None
                self.footsteps.append((tx, ty, math.hypot(self.vx, self.vy) / m.ROOM_SPEED))   # sound, particles
                if isinstance(key, tuple) and key[0] == 'webs':                   # stepping on a web plucks it
                    self.weaver.pluck_key(key, WEB_STEP_PLUCK * random.choice((-1, 1)))
            return
        d = math.hypot(leg.foot[0] - tx, leg.foot[1] - ty)
        if d > self.STEP_DIST and (feet_up in (-1, leg.group) or d > self.FORCE_STEP_DIST):
            leg.up = True                                                 # lift: rise off the surface, head out
            leg.planted = False
            leg.on = None
            leg.foot[0] -= self.LIFT * math.sin(math.radians(self.tilt))   # off the surface, along body up
            leg.foot[1] -= self.LIFT * math.cos(math.radians(self.tilt))
            leg.foot[0] = lerp(leg.foot[0], tx, 0.25)
            leg.foot[1] = lerp(leg.foot[1], ty, 0.25)
            self.feet_up = feet_up = leg.group

    def draw_tilt(self):
        """The drawn body angle snaps to 5 degree steps (round_to(tilt, 5), L880), like the pixel art."""
        return round(self.tilt / 5.0) * 5.0

    def state(self):
        return 'grapple' if self.anchor else 'air' if not self.grounded else 'walk' if abs(self.vx) > 5 else 'idle'
