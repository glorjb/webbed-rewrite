"""Impact sparks (the game's pt_spark), thrown by metal surfaces.

Recovered (check_impact, trigger_impact_particles, oMetal_Alarm_5, oPlayer_Step_0 L536 / L1323,
oParticleEffectsRenderer_Create_0 L170-L180):
  * three things hit a surface: a collision that changes the speed by more than 1 px/frame (direction = the velocity
    before it, strength = |dv|), a jump (direction = away from the jump, strength = the jump speed, 4), and a web that
    sticks (direction = the shot's, strength 2);
  * a hit only arms the surface: alarm[5] = 1, so it answers on the next step, and of several hits in one step the
    strongest counts (a weaker one does not replace it);
  * ordinary ground (oSolid) answers with nothing. Metal throws clamp(floor(strength / 2), 0, 2) * 1.5 sparks in
    direction hit + 180 +- 60;
  * a spark: speed 2..6 px/frame, -0.05 per frame, gravity 0.05 downwards, life 15..30 frames, colour white ->
    orange -> red over its life, alpha 0.95, sprite turned along its path.

DESKTOP: windows are the metal of this world (window edges spark); the taskbar, page elements and webs are ordinary
ground. APPROX: the count 1.5 is taken as 1 (whole particles).
"""
import math
import random

import webbed_model as m

SPREAD = 60.0
SPEED_MIN, SPEED_MAX, SPEED_INCR = 2.0, 6.0, -0.05
GRAVITY = 0.05
LIFE_MIN, LIFE_MAX = 15, 30
ALPHA = 0.95
COLOURS = ((255, 255, 255), (255, 160, 64), (255, 0, 0))    # 16777215, 4235519, 255 (GameMaker: BGR)
WEB_HIT = 2.0                                               # oPlayer_Step_0 L536
MIN_DV = 1.0                                                # check_impact L25
METAL, GROUND = 5, 2                                        # `material` of oMetal and oSolid


def material(key):
    """Game material of a collider key ((source, id), or 'floor' / 'wall' / 'ceiling' for the room's edges)."""
    return METAL if isinstance(key, tuple) and key[0] == 'windows' else GROUND


def spark_count(strength):
    return int(min(2, max(0, math.floor(strength / 2))) * 1.5)


def colour(f):
    """part_type_color3: first to second over the first half of the life, second to third over the rest."""
    a, b = (COLOURS[0], COLOURS[1]) if f < 0.5 else (COLOURS[1], COLOURS[2])
    t = f * 2 if f < 0.5 else f * 2 - 1
    return tuple(int(round(u + (v - u) * t)) for u, v in zip(a, b))


class Spark:
    __slots__ = ('x', 'y', 'speed', 'dir', 'age', 'life')

    def __init__(self, x, y, speed, direction, life):
        self.x, self.y, self.speed, self.dir, self.age, self.life = x, y, speed, direction, 0, life

    def step(self):
        self.age += 1
        self.speed = max(0.0, self.speed + SPEED_INCR)
        vx, vy = m.lengthdir_x(self.speed, self.dir), m.lengthdir_y(self.speed, self.dir) + GRAVITY
        self.speed, self.dir = math.hypot(vx, vy), m.point_direction(0, 0, vx, vy)
        self.x += vx
        self.y += vy
        return self.age < self.life

    @property
    def fraction(self):
        return self.age / self.life


class Sparks:
    def __init__(self, rng=None):
        self.items = []
        self.armed = {}                 # surface key -> (x, y, direction, strength)
        self.rng = rng or random.Random()

    def hit(self, key, x, y, direction, strength):
        """trigger_impact_particles(surface, x, y, direction, strength)."""
        if material(key) != METAL:
            return
        old = self.armed.get(key)
        if old is None or old[3] <= strength:
            self.armed[key] = (x, y, direction, strength)

    def step(self):
        """One frame: move the sparks, then let the surfaces armed on the previous step answer."""
        self.items = [s for s in self.items if s.step()]
        armed, self.armed = self.armed, {}
        r = self.rng
        for x, y, d, strength in armed.values():
            for _ in range(spark_count(strength)):
                self.items.append(Spark(x, y, r.uniform(SPEED_MIN, SPEED_MAX), d + 180 + r.uniform(-SPREAD, SPREAD),
                                        r.randint(LIFE_MIN, LIFE_MAX)))
