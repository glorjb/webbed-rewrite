"""Body, legs and pedipalps as recovered from draw_spider (docs/P1_REVERSE_ENGINEERING.md, section 12)."""
import math
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path[:0] = [ROOT, os.path.join(ROOT, 'sim')]

from desktop.colliders import World  # noqa: E402
from desktop.spider import JUMP_ANIM, LEGSPAN, R, Input, Spider, angle_difference  # noqa: E402

FLOOR = 500


def spider(x=400, y=FLOOR - R):
    return Spider(World([(0, 0, 800, FLOOR)]), x=x, y=y)


def inp(**k):
    i = Input()
    i.aim = (400, 0)
    for n, v in k.items():
        setattr(i, n, v)
    return i


def run(sp, n, **k):
    for _ in range(n):
        sp.step(inp(**k))


class Legs(unittest.TestCase):
    def test_reach_and_hips(self):
        legs = sorted(spider().legs, key=lambda l: l.index)
        for leg, reach, hip in zip(legs, (-15, -10.71, -6.43, -2.14, 2.14, 6.43, 10.71, 15),
                                   (-5, -4, -3, -2, 2, 3, 4, 5)):
            self.assertAlmostEqual(leg.reach, reach, places=2)
            self.assertAlmostEqual(leg.hip_x, hip)

    def test_feet_reach_ahead_of_a_walking_body(self):
        sp = spider()
        run(sp, 30)
        leg = sp.legs[0]
        self.assertAlmostEqual(sp.ground_target(leg)[0] - sp.x, leg.reach - 1.5 * leg.side)
        sp.vx = 120.0                                              # 2 px/frame
        self.assertAlmostEqual(sp.ground_target(leg)[0] - sp.x, leg.reach - 1.5 * leg.side + 6)

    def test_legs_never_overstretch(self):
        sp = spider()
        for f in range(400):
            sp.step(inp(hm=1 if f % 160 < 80 else -1, jump_pressed=f % 50 == 0, grapple=f % 90 > 40, aim=(500, 0)))
            body = sp.body_points()
            for leg in sp.legs:
                hx, hy = sp.hip(leg, body)
                self.assertLess(math.hypot(leg.foot[0] - hx, leg.foot[1] - hy), LEGSPAN + 12)


class Body(unittest.TestCase):
    def test_head_leans_to_the_cursor_and_abdomen_away(self):
        sp = spider()
        sp.breath = 0
        for aim, dx in (((800, sp.y), 1), ((0, sp.y), -1)):
            sp.aim = aim
            abx, aby, hx, hy = sp.body_points()
            self.assertAlmostEqual(hx - sp.x, 4 * dx)
            self.assertAlmostEqual(abx - sp.x, -2 * dx)
            self.assertAlmostEqual(aby - sp.y, -4)                 # sx, sy: 4 px up the body
            self.assertAlmostEqual(hy - sp.y, -6)
        sp.aim = (sp.x + 16, sp.y)                                 # close cursor: distance / 16
        self.assertAlmostEqual(sp.body_points()[2] - sp.x, 1)

    def test_breathing_moves_head_and_abdomen_apart(self):
        sp = spider()
        gaps = []
        for sp.breath in range(120):
            _, aby, _, hy = sp.body_points()
            gaps.append(aby - hy)
        self.assertAlmostEqual(max(gaps) - min(gaps), 4)           # 1 px each way, each
        self.assertLess(len(set(round(g, 6) for g in gaps)), 9)    # in thirds of a pixel: few repaints

    def test_laser_throws_the_body_back_and_lights_the_eyes(self):
        sp = spider()
        run(sp, 30, aim=(800, FLOOR - R))
        rest = sp.body_points()[2]
        sp.step(inp(laser=True, aim=(800, FLOOR - R)))
        self.assertEqual(sp.lasers.kick(), 1.0)
        self.assertLess(sp.body_points()[2] - sp.x, rest - sp.x - 2)
        run(sp, 12)
        self.assertEqual(sp.lasers.kick(), 0.0)

    def test_web_shot_does_not_light_the_eyes(self):
        sp = spider()
        sp.step(inp(grapple=True))
        self.assertTrue(sp.fired)
        self.assertEqual(sp.lasers.kick(), 0.0)


class Turning(unittest.TestCase):
    def test_hangs_with_its_feet_to_the_web(self):
        sp = spider()
        run(sp, 60, grapple=True)
        self.assertIsNotNone(sp.anchor)
        self.assertFalse(sp.grounded)
        self.assertAlmostEqual(abs(sp.tilt), 180, delta=5)         # straight below the anchor
        sx, sy = sp.spinneret()
        self.assertGreater(sy, sp.y)                               # the body is turned over
        for leg in sp.legs:
            self.assertFalse(leg.up)
            self.assertLess(leg.foot[1], sy)
            self.assertAlmostEqual(math.hypot(leg.foot[0] - sx, leg.foot[1] - sy), 0.75 * LEGSPAN, delta=6)

    def test_letting_go_spins_until_it_lands_upright(self):
        sp = spider(x=200)
        run(sp, 45, grapple=True, aim=(500, 0))
        self.assertEqual(sp.foot_mode, 'hang')
        before, turned = sp.tilt, 0.0
        for _ in range(15):
            sp.step(inp())
            turned += angle_difference(sp.tilt, before)
            before = sp.tilt
        self.assertGreater(abs(turned), 30)
        run(sp, 240)
        self.assertTrue(sp.grounded)
        self.assertEqual(sp.tilt, 0.0)
        self.assertTrue(all(leg.planted for leg in sp.legs))

    def test_a_jump_stays_upright_and_leaves_the_feet_behind(self):
        sp = spider()
        run(sp, 40)
        feet = [leg.foot[1] for leg in sp.legs]
        sp.step(inp(jump_pressed=True))
        self.assertEqual(sp.jump_timer, JUMP_ANIM - 1)
        self.assertAlmostEqual(min(leg.foot[1] for leg in sp.legs), min(feet), delta=5)   # not snapped to the body
        for _ in range(20):
            sp.step(inp())
            self.assertEqual(sp.tilt, 0.0)


class Palps(unittest.TestCase):
    def test_rest_position(self):
        sp = spider(y=200)
        sp.aim = (sp.x, sp.y - 300)
        sp.breath = 0
        sp.palps.rng.random = lambda: 1.0                          # no fidgeting
        body = sp.body_points()
        for _ in range(60):
            sp.palps.step(sp, body)
        (_, _, lx, ly, la, ls), (_, _, rx, ry, ra, rs) = sp.palps.arms
        self.assertAlmostEqual(lx - body[2], 6, places=3)
        self.assertAlmostEqual(rx - body[2], -6, places=3)
        self.assertAlmostEqual(ly - body[3], 8 - 2, places=3)      # half the lean toward the cursor above
        self.assertAlmostEqual(angle_difference(la, 240), 0, places=3)
        self.assertAlmostEqual(angle_difference(ra, 300), 0, places=3)

    def test_they_reach_for_a_wall_in_front_of_the_head(self):
        sp = spider(x=800 - R)
        run(sp, 60, aim=(2000, sp.y))
        self.assertAlmostEqual(sp.palps.reach, 4, delta=0.1)
        self.assertAlmostEqual(angle_difference(sp.palps.angle, 0), 0, delta=2)
        run(sp, 90, aim=(0, sp.y))
        self.assertLess(sp.palps.reach, 0.1)


if __name__ == '__main__':
    unittest.main()
