"""Web walking on strands at any angle (feet on the strand, body rotated to fit), the strand bending under the
spider, and grappling a strand without adding a node."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'sim'))
import webbed_model as m                                     # noqa: E402
from desktop import webs as W                                # noqa: E402
from desktop.colliders import World                          # noqa: E402
from desktop.spider import Spider, Input, R                  # noqa: E402


def world():
    return World([(0, 0, 1000, 500)])


def fixed(wv, x1, y1, x2, y2):
    a, b = W.Node(x1, y1, W.End(x1, y1)), W.Node(x2, y2, W.End(x2, y2))
    wv.nodes += [a, b]
    s = W.Strand(a, b)
    wv.strands.append(s)
    return s


def run(sp, inp, n):
    for _ in range(n):
        sp.step(inp)


def dist_to(st, x, y):
    return st.closest(x, y)[0]


class AnyAngle(unittest.TestCase):
    def test_lands_on_a_diagonal_strand_and_stands_rotated(self):
        w = world()
        sp = Spider(w, x=420, y=150)
        st = fixed(sp.weaver, 200, 400, 700, 150)              # rising to the right, about 26.6 degrees
        sp.weaver.step(sp, Input(), w)
        run(sp, Input(), 90)
        self.assertIsNotNone(sp.cling)
        ang = math.degrees(math.atan2(250, 500))
        self.assertAlmostEqual(sp.tilt, ang, delta=3)          # body up = the strand's upper normal
        self.assertAlmostEqual(dist_to(st, sp.x, sp.y), R, delta=st.dip + 1.0)
        planted = [l for l in sp.legs if not l.up]
        self.assertTrue(planted)
        for leg in planted:                                    # feet on the strand
            self.assertLess(dist_to(st, *leg.foot), abs(st.dip) + 0.5)
        i = Input()
        i.hm = 1
        run(sp, i, 30)
        t0 = sp.web_t
        run(sp, i, 30)
        moved = (sp.web_t - t0) * st.current()
        self.assertAlmostEqual(moved / 30, m.WEBWALK_SPD, delta=0.3)   # webwalk_spd 3 px/step along it
        self.assertLess(sp.y, 400 - R)                         # walked uphill

    def test_hangs_upside_down_under_a_strand(self):
        w = world()
        sp = Spider(w, x=400, y=489)
        st = fixed(sp.weaver, 100, 420, 700, 420)
        sp.weaver.step(sp, Input(), w)
        run(sp, Input(), 30)
        i = Input()
        i.jump_pressed = True
        sp.step(i)
        run(sp, Input(), 60)
        self.assertIsNotNone(sp.cling)
        self.assertEqual(sp.web_side * st.perp()[1], 1)       # on the underside
        run(sp, Input(), 40)                                  # the turn overshoots, then settles (L878-L880)
        self.assertAlmostEqual(abs(sp.tilt), 180, delta=3)
        self.assertGreater(sp.y, 420)
        i = Input()
        i.hm = -1
        x0 = sp.x
        run(sp, i, 40)
        self.assertLess(sp.x, x0 - 60)                         # walks along under it
        i = Input()
        i.down = True
        sp.step(i)
        self.assertIsNone(sp.cling)                            # S lets go

    def test_carries_on_across_a_junction(self):
        w = world()
        sp = Spider(w, x=150, y=200)
        wv = sp.weaver
        a = fixed(wv, 100, 300, 400, 300)
        b_end = W.Node(600, 150, W.End(600, 150))
        wv.nodes.append(b_end)
        wv.strands.append(W.Strand(a.b, b_end))                # a second strand from a's right end, up to the right
        wv.step(sp, Input(), w)
        run(sp, Input(), 60)
        self.assertIsNotNone(sp.cling)
        i = Input()
        i.hm = 1
        run(sp, i, 150)
        self.assertIsNotNone(sp.cling)
        self.assertLess(sp.y, 300 - R - 20)                    # went on up the second strand
        self.assertAlmostEqual(sp.tilt, math.degrees(math.atan2(150, 200)), delta=4)

    def test_jumps_off_away_from_the_strand(self):
        w = world()
        sp = Spider(w, x=400, y=200)
        fixed(sp.weaver, 100, 300, 700, 300)
        sp.weaver.step(sp, Input(), w)
        run(sp, Input(), 60)
        i = Input()
        i.jump_pressed = True
        sp.step(i)
        self.assertIsNone(sp.cling)
        self.assertLess(sp.vy, -0.9 * 4 * m.ROOM_SPEED)        # jump_power 4 px/step off the strand


class Bending(unittest.TestCase):
    def test_strand_dips_under_the_spider_and_springs_back(self):
        w = world()
        sp = Spider(w, x=400, y=200)
        st = fixed(sp.weaver, 100, 300, 700, 300)
        sp.weaver.step(sp, Input(), w)
        run(sp, Input(), 90)
        self.assertGreater(st.dip * st.perp()[1], 0.5)        # pressed down ...
        self.assertLessEqual(abs(st.dip), W.DIP_OVERSHOOT * W.DIP_MAX + 1e-9)    # ... but not much
        self.assertEqual(len(sp.weaver.draw_segments()), 2)    # drawn bent at the spider
        kx, ky = st.point(st.dip_t)
        self.assertAlmostEqual(kx, sp.x, delta=1.0)
        i = Input()
        i.jump_pressed = True
        sp.step(i)
        run(sp, Input(), 35)
        self.assertIsNone(sp.cling)                            # still in the air
        self.assertEqual(st.dip, 0.0)                          # sprang back

    def test_landing_bounces(self):
        w = world()
        sp = Spider(w, x=400, y=60)
        st = fixed(sp.weaver, 100, 300, 700, 300)
        sp.weaver.step(sp, Input(), w)
        dips = []
        for _ in range(90):
            sp.step(Input())
            dips.append(st.dip * st.perp()[1])
        self.assertGreater(max(dips), dips[-1] + 0.3)          # overshoots, then settles

    def test_short_strand_bends_less(self):
        w = world()
        sp = Spider(w, x=400, y=200)
        st = fixed(sp.weaver, 380, 300, 420, 300)              # 40 px
        sp.weaver.step(sp, Input(), w)
        run(sp, Input(), 90)
        self.assertLessEqual(abs(st.dip), W.DIP_OVERSHOOT * W.DIP_MAX_FRAC * 40 + 1e-9)


class GrappleStrand(unittest.TestCase):
    def test_grapple_holds_a_point_without_a_node(self):
        w = world()
        sp = Spider(w, x=400, y=489)
        wv = sp.weaver
        st = fixed(wv, 100, 200, 700, 200)
        wv.step(sp, Input(), w)
        run(sp, Input(), 20)
        nodes = len(wv.nodes)
        i = Input()
        i.grapple, i.aim = True, (500, 200)
        run(sp, i, 40)
        self.assertIsInstance(sp.anchor_end, W.StrandPoint)
        self.assertEqual(len(wv.nodes), nodes)                 # no dot added
        self.assertEqual(len(wv.strands), 1)
        self.assertGreater(st.dip * st.perp()[1], 0.5)        # pulled toward the spider a little
        self.assertLessEqual(abs(st.dip), W.DIP_OVERSHOOT * W.DIP_MAX + 1e-9)
        self.assertAlmostEqual(sp.anchor[1], st.point(sp.anchor_end.t)[1], delta=0.1)   # follows the bend (1 frame)

    def test_grapple_point_survives_a_split_and_lets_go_when_cut(self):
        w = world()
        sp = Spider(w, x=400, y=489)
        wv = sp.weaver
        st = fixed(wv, 100, 200, 700, 200)
        p = W.StrandPoint(wv, st, 0.75)
        wv.split(st, 0.25)                                     # another web joined elsewhere on it
        self.assertTrue(p.update(w))
        self.assertAlmostEqual(p.x, 550, delta=0.5)
        for s in list(wv.strands):
            if s.closest(550, 200)[0] < 1:
                wv.cut(s, s.proj(550, 200))
        self.assertFalse(p.update(w))


if __name__ == '__main__':
    unittest.main()
