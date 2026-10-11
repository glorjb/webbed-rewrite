"""Desktop prototype: movement and grappling are composed, never exclusive (Part A), and the collider world.
Expected values are derived from the recovered / validated formulas, not from the prototype's own output."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'sim'))
import webbed_model as m                                     # noqa: E402
from desktop import colliders as C                           # noqa: E402
from desktop.spider import Spider, Input, R, MASS, AIR_CONTROL_N, JUMP_PXPS   # noqa: E402

H = 1 / 60


def world(boxes=None, colliders=None):
    w = C.World([(0, 0, 800, 500)], boxes or {})
    if colliders:
        w.set_source('test', colliders)
    return w


def settle(sp, inp, n=40):
    for _ in range(n):
        sp.step(inp)


class SimultaneousInput(unittest.TestCase):
    def test_walking_force_applies_while_attached_on_the_ground(self):
        sp = Spider(world(), x=300, y=489)
        settle(sp, Input())
        sp.anchor = (600.0, 50.0)                      # far anchor: blend weight 0, pull = 5 N toward it
        i = Input()
        i.hm = 1
        f = sp.compose_forces(i)
        self.assertIn('walk', f)
        self.assertIn('grapple', f)
        self.assertAlmostEqual(f['walk'][0], m.walk_level_force_n(sp.vx / 60, 1))
        d = m.player_bbox_distance(sp.x, sp.y, 0, 600, 50)
        self.assertGreater(d, 74)
        self.assertAlmostEqual(math.hypot(*f['grapple']), m.PULL_POWER, places=6)

    def test_walking_continues_while_the_shot_flies(self):
        sp = Spider(world(), x=300, y=489)
        settle(sp, Input())
        i = Input()
        i.hm, i.grapple, i.aim = 1, True, (300, -10000)   # shot straight up, out of the room: flies a few frames
        x0 = sp.x
        sp.step(i)
        self.assertIsNotNone(sp.shot)
        self.assertIsNone(sp.anchor)
        self.assertIn('walk', sp.forces)
        self.assertNotIn('grapple', sp.forces)
        settle(sp, i, 10)
        self.assertGreater(sp.x, x0 + 5)

    def test_air_steering_adds_to_grapple_gravity_and_drag(self):
        sp = Spider(world(), x=300, y=200)
        sp.vx, sp.vy = 30.0, -20.0
        sp.anchor = (300.0, 100.0)
        i = Input()
        i.hm = -1
        f = sp.compose_forces(i)
        self.assertEqual(set(f), {'air_steer', 'grapple', 'drag', 'gravity'})
        self.assertAlmostEqual(f['air_steer'][0], -m.WALKFORCE / 4)     # L1282: io.hm * walkforce / 4
        self.assertAlmostEqual(f['gravity'][1], MASS * 10.0)
        # the integrated velocity change is exactly the sum of all components (semi-implicit Euler)
        vx0, vy0 = sp.vx, sp.vy
        sp.step(i)
        F = sp.forces
        ex = vx0 + sum(v[0] for v in F.values()) / MASS / m.M_PER_PX * H
        ey = vy0 + sum(v[1] for v in F.values()) / MASS / m.M_PER_PX * H
        self.assertAlmostEqual(sp.vx, ex, places=6)
        self.assertAlmostEqual(sp.vy, ey, places=6)

    def test_air_steering_is_weaker_than_walking(self):
        self.assertAlmostEqual(AIR_CONTROL_N, 1.25)
        self.assertLess(AIR_CONTROL_N, m.walk_level_force_n(0.0, 1))

    def test_no_input_no_steering_force(self):
        sp = Spider(world(), x=300, y=200)
        self.assertNotIn('air_steer', sp.compose_forces(Input()))

    def test_jump_with_a_web_out(self):
        sp = Spider(world(), x=300, y=489)
        settle(sp, Input())
        i = Input()
        i.grapple, i.aim = True, (300, -10000)
        sp.step(i)
        i.jump_pressed = True
        sp.step(i)
        self.assertLess(sp.vy, -JUMP_PXPS * 0.9)
        self.assertIsNotNone(sp.shot)


class ColliderWorld(unittest.TestCase):
    def test_one_way_platform_from_below_and_above(self):
        plat = C.platform('a', 'test', 250, 300, 350, 300)
        sp = Spider(world(colliders=[plat]), x=300, y=489)
        settle(sp, Input())
        i = Input()
        i.jump_pressed = True                            # 82 px jump: from 489 up through y=300? no: top at 407
        sp.step(i)
        sp2 = Spider(world(colliders=[C.platform('a', 'test', 250, 450, 350, 450)]), x=300, y=489)
        settle(sp2, Input())
        sp2.step(i)
        settle(sp2, Input(), 120)
        self.assertEqual(sp2.ground_id, ('test', 'a'))   # jumped up through it, landed on top
        self.assertAlmostEqual(sp2.y, 450 - R, places=3)

    def test_drop_through_with_down(self):
        sp = Spider(world(colliders=[C.platform('a', 'test', 250, 450, 350, 450)]), x=300, y=430)
        settle(sp, Input())
        self.assertEqual(sp.ground_id, ('test', 'a'))
        i = Input()
        i.down = True
        settle(sp, i, 120)                               # 40 px drop (~29 frames) plus a small bounce
        self.assertEqual(sp.ground_id, 'floor')

    def test_ride_a_scrolling_platform_and_fall_when_removed(self):
        w = world(colliders=[C.platform('a', 'test', 250, 400, 350, 400)])
        sp = Spider(w, x=300, y=380)
        settle(sp, Input())
        for k in range(10):
            w.set_source('test', [C.platform('a', 'test', 250, 400 - 4 * (k + 1), 350, 400 - 4 * (k + 1))])
            sp.step(Input())
        self.assertAlmostEqual(sp.y, 360 - R, delta=0.5)
        w.set_source('test', [])
        settle(sp, Input(), 150)                         # ~130 px fall plus a small bounce
        self.assertEqual(sp.ground_id, 'floor')

    def test_grapple_anchor_on_a_platform_follows_and_detaches(self):
        w = world(colliders=[C.platform('a', 'test', 200, 200, 400, 200)])
        sp = Spider(w, x=300, y=489)
        settle(sp, Input())
        i = Input()
        i.grapple, i.aim = True, (300, 0)
        settle(sp, i, 12)
        self.assertEqual(sp.anchor_ref[0], ('test', 'a'))
        w.set_source('test', [C.platform('a', 'test', 200, 180, 400, 180)])
        sp.step(i)
        self.assertAlmostEqual(sp.anchor[1], 180, places=6)
        w.set_source('test', [])
        sp.step(i)
        self.assertIsNone(sp.anchor)

    def test_sloped_platform_is_walkable(self):
        ramp = C.platform('r', 'test', 100, 480, 400, 380)
        sp = Spider(world(colliders=[ramp]), x=200, y=420)
        settle(sp, Input())
        self.assertEqual(sp.ground_id, ('test', 'r'))


if __name__ == '__main__':
    unittest.main()
