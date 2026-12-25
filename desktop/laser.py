"""Laser eyes (the game's oBullet): shots that cut woven strands; the cut pieces swing loose and fade away.

Recovered (lifts of oPlayer_Step_0 L1445-L1462, oBullet_*, split_web, oWeb_Step_0 / Alarm_0 / Draw_0):
  * while laser is held: shoot_timer -= 1 each frame; when it is < 0, shoot_timer = shoot_time (10) and an oBullet
    starts at the eyes with speed 16 px/frame toward the cursor; aLaserEyes at pitch random_range(0.95, 1.05); the
    spider gets a recoil force of 10 N away from the aim for that frame (init_spider_variables L154-L157);
  * the bullet flies straight: each step it pushes up with 10 * mass, cancelling gravity (oBullet_Step_0 L27); Box2D
    linear damping 0.1 (object properties);
  * each step it tests the 32 px segment ahead of it (along its angle) against every anchored web; each one crossed
    is split there (split_web) and both new loose nodes get the bullet's velocity as a force; after a cut the bullet
    is destroyed (oBullet_Step_0 L5-L24: local_70 = true at the hit);
  * it is destroyed on hitting a solid; destroying it puts an oBulletImpact (sBulletImpact, 5 frames at 30 fps) 16 px
    ahead and cuts once more along the same 32 px segment (oBullet_Destroy_0);
  * split_web: aTwangSnap at the cut point, pitch clamp(75 / max(length, 1), 0.01, 100); each side whose current length
    is at least 20 px survives as a strand from its old end to a new loose oWebNode at the cut, with its share of the
    rest length; a web with a loose end (an oWebNode holding <= 1 web) starts fading: alarm[1] = fade_time (120) and
    it is drawn with alpha alarm[1] / fade_time, then destroyed. Meanwhile the loose node is a physics body: gravity
    and the web's own tension make the piece swing from what it is still attached to.
"""
import math
import random

import webbed_model as m

SHOOT_TIME = 10               # shoot_time (init_spider_variables L157)
SPEED = 16.0                  # px/frame (oPlayer_Step_0 L1452, 0x41800000)
RECOIL_N = 10.0               # recoil (init_spider_variables L154)
REACH = 32.0                  # cut test segment ahead of the bullet (oBullet_Step_0 L6, 0x42000000)
IMPACT_AHEAD = 16.0           # oBullet_Destroy_0 L2
DAMPING = 0.1                 # oBullet linearDamping
IMPACT_FRAMES = 10            # sBulletImpact: 5 frames at 30 fps, destroyed at animation end (Other_7)
SPRITE_FRAMES = 40            # sBullet: 40 frames at 60 fps
MAX_AGE = 600                 # DESKTOP: a shot that never hits anything is dropped after 10 s
H = 1.0 / 60.0


class Shot:
    __slots__ = ('x', 'y', 'vx', 'vy', 'age', 'alive')

    def __init__(self, x, y, vx, vy):
        self.x, self.y, self.vx, self.vy, self.age, self.alive = x, y, vx, vy, 0, True

    @property
    def angle(self):
        return m.point_direction(0, 0, self.vx, self.vy)

    def ahead(self, dist):
        a = math.radians(self.angle)
        return self.x + math.cos(a) * dist, self.y - math.sin(a) * dist


class Lasers:
    def __init__(self, rng=None):
        self.shots = []
        self.impacts = []          # [x, y, age]
        self.timer = 0             # shoot_timer
        self.recoil_dir = 0.0
        self.rng = rng or random.Random()

    def fire(self, sp, aim):
        ex, ey = sp.eyes()
        d = m.point_direction(ex, ey, aim[0], aim[1])
        self.shots.append(Shot(ex, ey, m.lengthdir_x(SPEED, d), m.lengthdir_y(SPEED, d)))
        rd = self.recoil_dir = d + 180
        return m.lengthdir_x(RECOIL_N, rd), m.lengthdir_y(RECOIL_N, rd)

    def kick(self):
        """How far the body is thrown back by the last shot, 1 .. 0 (draw_spider L69-L70)."""
        return (max(0, self.timer) / SHOOT_TIME) ** 2

    def trigger(self, sp, inp):
        """oPlayer_Step_0 L1446-L1462. Returns the recoil force (N) for this frame or None."""
        self.timer -= 1
        if getattr(inp, 'laser', False) and self.timer < 0:
            self.timer = SHOOT_TIME
            return self.fire(sp, inp.aim)
        return None

    def _cut(self, shot, weaver):
        x2, y2 = shot.ahead(REACH)
        nodes = weaver.cut_segment(shot.x, shot.y, x2, y2)
        for n in nodes:                                # physics_apply_force(..., other.phy_speed_x, phy_speed_y)
            n.fx_ext += shot.vx
            n.fy_ext += shot.vy
        return bool(nodes)

    def _destroy(self, shot, weaver):
        shot.alive = False
        ix, iy = shot.ahead(IMPACT_AHEAD)
        self.impacts.append([ix, iy, 0])
        self._cut(shot, weaver)

    def step(self, weaver, world):
        """Move the shots one frame, cutting strands and stopping at solids (before the web simulation)."""
        for imp in self.impacts:
            imp[2] += 1
        self.impacts = [i for i in self.impacts if i[2] < IMPACT_FRAMES]
        damp = 1.0 / (1.0 + H * DAMPING)
        for s in self.shots:
            s.age += 1
            if self._cut(s, weaver):
                self._destroy(s, weaver)
                continue
            s.vx *= damp
            s.vy *= damp
            nx, ny = s.x + s.vx, s.y + s.vy
            hit = world.raycast(s.x, s.y, nx, ny, skip_sources=('webs',))
            if hit:
                s.x, s.y = hit[0], hit[1]
                self._destroy(s, weaver)
            elif s.age > MAX_AGE or not world.inside_room(nx, ny):
                s.alive = False
            else:
                s.x, s.y = nx, ny
        self.shots = [s for s in self.shots if s.alive]

    def sprite_frame(self, shot):
        return min(shot.age, SPRITE_FRAMES - 1)

    def clear(self):
        self.shots, self.impacts = [], []
