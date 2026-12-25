"""Impact sparks: check_impact, trigger_impact_particles, oMetal_Alarm_5 and the pt_spark particle type."""
import math
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'sim')]

from desktop import audio as AU  # noqa: E402
from desktop import particles as PT  # noqa: E402
from desktop.colliders import World, platform  # noqa: E402
from desktop.spider import R, Input, Spider  # noqa: E402

WIN = ('windows', '1.t')


def world(source='windows'):
    w = World([(0, 0, 1000, 600)])
    w.set_source(source, [platform('1.t', source, 100, 300, 900, 300)])
    return w


def run(sp, n, **kw):
    """Step n frames; returns the sparks born, as (frame, spark)."""
    born, seen = [], set()
    for i in range(n):
        inp = Input()
        for k, v in kw.items():
            setattr(inp, k, v(i) if callable(v) else v)
        sp.step(inp)
        for s in sp.sparks.items:
            if id(s) not in seen:
                seen.add(id(s))
                born.append((i, s))
    return born


class Rules(unittest.TestCase):
    def test_count(self):                                   # clamp(floor(strength / 2), 0, 2) * 1.5
        self.assertEqual([PT.spark_count(v) for v in (1.5, 2, 3.9, 4, 20)], [0, 1, 1, 3, 3])

    def test_only_metal_answers(self):
        sp = PT.Sparks(random.Random(1))
        for key in ('floor', 'wall', ('uia:1', 'x'), ('webs', 's1')):
            sp.hit(key, 0, 0, 270, 10)
        sp.step()
        self.assertEqual(sp.items, [])
        sp.hit(WIN, 0, 0, 270, 10)
        self.assertEqual(sp.items, [])                      # alarm[5] = 1: on the next step
        sp.step()
        self.assertEqual(len(sp.items), 3)

    def test_strongest_hit_wins(self):
        sp = PT.Sparks(random.Random(1))
        sp.hit(WIN, 1, 1, 270, 4)
        sp.hit(WIN, 9, 9, 270, 2)
        sp.step()
        self.assertEqual([(s.x, s.y) for s in sp.items], [(1, 1)] * 3)

    def test_spray_and_life(self):
        sp = PT.Sparks(random.Random(4))
        for _ in range(100):
            sp.hit(WIN, 0, 0, 270, 4)                       # hit from above: sparks go up, 90 +- 60 degrees
            sp.step()
            for s in sp.items:
                if s.age == 0:
                    self.assertTrue(30 <= s.dir % 360 <= 150)
                    self.assertTrue(2 <= s.speed <= 6)
                    self.assertTrue(15 <= s.life <= 30)
        for _ in range(30):
            sp.step()
        self.assertEqual(sp.items, [])

    def test_flight(self):
        s = PT.Spark(0, 0, 4.0, 0.0, 30)
        s.step()
        self.assertAlmostEqual(s.x, 3.95)                   # speed - 0.05, then gravity 0.05 down
        self.assertAlmostEqual(s.y, 0.05)
        self.assertAlmostEqual(s.speed, math.hypot(3.95, 0.05))

    def test_colour(self):
        self.assertEqual([PT.colour(f) for f in (0, 0.5, 1)], list(PT.COLOURS))


class InTheWorld(unittest.TestCase):
    def test_landing_on_a_window_sparks_once(self):
        sp = Spider(world(), x=500, y=100)
        born = run(sp, 120)
        self.assertTrue(sp.grounded)
        first = born[0][0]
        self.assertEqual([i for i, _ in born], [first] * 3)

    def test_landing_on_page_or_floor_does_not(self):
        self.assertEqual(run(Spider(world('uia:7'), x=500, y=100), 120), [])
        self.assertEqual(run(Spider(world(), x=50, y=300), 120), [])

    def test_jumping_off_a_window(self):
        sp = Spider(world(), x=500, y=300 - R)
        run(sp, 30)
        born = run(sp, 5, jump_pressed=lambda i: i == 0)
        self.assertEqual([i for i, _ in born], [1] * 3)

    def test_standing_and_walking_do_not(self):
        sp = Spider(world(), x=300, y=300 - R)
        self.assertEqual(run(sp, 120, hm=1), [])

    def test_web_hit(self):
        sp = Spider(world(), x=500, y=500)
        born = run(sp, 30, grapple=True, aim=(500, 200))
        self.assertGreaterEqual(len(born), 1)
        self.assertAlmostEqual(born[0][1].dir % 360, 270, delta=62)     # back towards the spider

    def test_landing_sound_follows_the_material(self):
        for source, names in (('windows', AU.IMPACT_DEFAULT), ('uia:7', AU.IMPACT_SOFT)):
            sp = Spider(world(source), x=500, y=100)
            for _ in range(120):
                sp.step(Input())
                if abs(sp.impact) > 4:
                    break
            played = []
            sfx = AU.Sfx.__new__(AU.Sfx)
            sfx.__init__(type('Mx', (), {'playing': lambda *a: False})(), random.Random(1))
            sfx.play = lambda name, *a, **k: played.append(name)
            sfx.step(sp)
            self.assertTrue([n for n in played if n in names], (source, played))


if __name__ == '__main__':
    unittest.main()
