"""Laser eyes: firing rate, flight, recoil, cutting strands (split_web) and the cut pieces swinging and fading."""
import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'sim'))
from desktop import laser as L                               # noqa: E402
from desktop import webs as W                                # noqa: E402
from desktop.colliders import World                          # noqa: E402
from desktop.spider import Spider, Input, R                  # noqa: E402


class Eyes:
    def __init__(self, x, y):
        self.p = (x, y)
        self.grounded, self.cling, self.anchor_end, self.forces = False, None, None, {}

    def eyes(self):
        return self.p


def pinned(x, y):
    return W.Node(x, y, W.End(x, y))


def web(weaver, x1, y1, x2, y2):
    a, b = pinned(x1, y1), pinned(x2, y2)
    weaver.nodes += [a, b]
    s = W.Strand(a, b)
    weaver.strands.append(s)
    return s


class Firing(unittest.TestCase):
    def test_one_shot_every_eleven_frames_while_held(self):
        lz = L.Lasers()
        inp = Input()
        inp.laser, inp.aim = True, (500, 100)
        fired = [i for i in range(34) if lz.trigger(Eyes(100, 100), inp) is not None]
        self.assertEqual(fired, [0, 11, 22, 33])               # shoot_timer = shoot_time (10), fires when < 0
        inp.laser = False
        self.assertIsNone(lz.trigger(Eyes(100, 100), inp))

    def test_flies_straight_at_16_px_per_frame(self):
        lz = L.Lasers()
        rx, ry = lz.fire(Eyes(100, 300), (900, 300))
        self.assertAlmostEqual(rx, -10.0)                        # recoil 10 N away from the aim
        self.assertAlmostEqual(ry, 0.0, places=9)
        world = World([(0, 0, 2000, 1000)])
        wv = W.Weaver()
        for _ in range(10):
            lz.step(wv, world)
        s = lz.shots[0]
        self.assertAlmostEqual(s.y, 300.0, places=6)            # gravity cancelled (oBullet_Step_0 L27)
        d = 1 / (1 + L.DAMPING / 60)                            # 16 px/frame, Box2D linear damping 0.1
        self.assertAlmostEqual(s.x, 100 + sum(16 * d ** k for k in range(1, 11)), places=6)

    def test_stops_at_a_solid_with_an_impact(self):
        world = World([(0, 0, 2000, 1000)])
        world.set_source('windows', [__import__('desktop.colliders', fromlist=['Collider']).Collider(
            'w1', 'windows', 'box', (400, 200, 600, 400))])
        lz = L.Lasers()
        lz.fire(Eyes(100, 300), (900, 300))
        wv = W.Weaver()
        for _ in range(40):
            lz.step(wv, world)
        self.assertEqual(lz.shots, [])
        self.assertEqual(len(lz.impacts), 0)                    # impact animation (10 frames) already over
        lz.fire(Eyes(100, 300), (900, 300))
        for _ in range(20):
            lz.step(wv, world)
            if lz.impacts:
                break
        self.assertAlmostEqual(lz.impacts[0][0], 400 + 16, delta=1)  # 16 px ahead of where it hit (Destroy L2)

    def test_recoil_pushes_the_spider_back(self):
        world = World([(0, 0, 2000, 1000)])
        a, b = Spider(world, x=500, y=300), Spider(world, x=500, y=300)
        inp = Input()
        inp.laser, inp.aim = True, (900, 300)
        a.step(inp)
        b.step(Input())
        self.assertLess(a.vx, b.vx)
        self.assertTrue(a.lasered)


class Cutting(unittest.TestCase):
    def setUp(self):
        self.world = World([(0, 0, 2000, 1000)])
        self.wv = W.Weaver()
        self.s = web(self.wv, 300, 200, 700, 200)

    def shoot_up(self, x):
        lz = L.Lasers()
        lz.fire(Eyes(x, 400), (x, 0))
        for _ in range(30):
            lz.step(self.wv, self.world)
            self.wv.simulate(Eyes(0, 0), self.world)
            if not lz.shots:
                break
        return lz

    def test_shot_cuts_the_strand_into_two_loose_pieces(self):
        lz = self.shoot_up(500)
        self.assertEqual(lz.shots, [])                          # destroyed by the cut (oBullet_Step_0 L23)
        self.assertEqual(len(lz.impacts), 1)
        self.assertNotIn(self.s, self.wv.strands)
        self.assertEqual(len(self.wv.strands), 2)
        self.assertTrue(all(s.fade for s in self.wv.strands))   # loose end: fading
        self.assertAlmostEqual(sum(s.length for s in self.wv.strands), self.s.length, places=6)
        self.assertEqual([e[0] for e in self.wv.events if e[0] == 'cut'], ['cut'])
        self.assertEqual(self.wv.colliders(), [])               # nothing to stand on any more
        self.assertEqual(self.wv.lines(), [])
        self.assertEqual(len(self.wv.fading_lines()), 2)

    def test_short_side_is_dropped(self):
        self.shoot_up(310)                                       # 10 px from the left end: < 20 px
        self.assertEqual(len(self.wv.strands), 1)
        self.assertIs(self.wv.strands[0].b, self.s.b)

    def test_pieces_swing_down_and_fade_away(self):
        self.shoot_up(500)
        loose = [n for n in self.wv.nodes if n.end is None]
        self.assertEqual(len(loose), 2)
        ys, xs, alphas = [], [], []
        for _ in range(W.FADE_TIME + 5):
            self.wv.simulate(Eyes(0, 0), self.world)
            if loose[0].alive:
                ys.append(loose[0].y)
                xs.append(loose[0].x)
            if self.wv.fading_lines():
                alphas.append(self.wv.fading_lines()[0][4])
        self.assertLess(min(xs), 300)                            # the taut piece whips back past its anchor (300, 200)
        self.assertLess(min(ys), 150)
        self.assertGreater(ys[-1], 200 + 40)                     # then swings down below it
        self.assertTrue(all(a2 <= a1 for a1, a2 in zip(alphas, alphas[1:])))
        self.assertEqual(self.wv.strands, [])                    # gone after fade_time
        self.assertTrue(all(n.end is not None for n in self.wv.nodes) or not self.wv.nodes)

    def test_shot_pushes_the_cut_ends(self):
        lz = L.Lasers()
        lz.fire(Eyes(500, 400), (500, 0))
        while lz.shots:
            lz.step(self.wv, self.world)
        loose = [n for n in self.wv.nodes if n.end is None]
        self.assertTrue(all(n.fy_ext < -10 for n in loose))      # the shot's velocity as a force (Step L14)
        self.wv.simulate(Eyes(0, 0), self.world)
        self.assertTrue(all(n.vy < 0 for n in loose))            # kicked upward first

    def test_junction_of_a_web_does_not_fade(self):
        wv = W.Weaver()
        s = web(wv, 300, 200, 700, 200)
        j = wv.split(s, 0.5)                                     # a free junction holding two strands
        wv.simulate(Eyes(0, 0), self.world)
        self.assertTrue(all(not st.fade for st in wv.strands))
        self.assertTrue(j.alive)


class SpiderLasers(unittest.TestCase):
    def test_spider_cuts_its_own_web(self):
        world = World([(0, 0, 2000, 1000)])
        sp = Spider(world, x=500, y=1000 - R)
        web(sp.weaver, 300, 600, 700, 600)
        inp = Input()
        inp.laser, inp.aim = True, (500, 0)
        sp.step(inp)
        inp.laser = False
        cut = False
        for _ in range(60):
            sp.step(inp)
            cut = cut or any(e[0] == 'cut' for e in sp.weaver.events)
        self.assertTrue(cut)
        self.assertTrue(all(s.fade for s in sp.weaver.strands))


if __name__ == '__main__':
    unittest.main()
