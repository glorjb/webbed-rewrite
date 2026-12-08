"""Web vibration (slack), plucks from feet and jumps, the aTwang note and the draw_rope wobble."""
import math
import os
import random
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'sim'))
import webbed_model as m                                     # noqa: E402
from desktop import audio as AU                              # noqa: E402
from desktop import webs as W                                # noqa: E402
from desktop.colliders import World                          # noqa: E402
from desktop.spider import Spider, Input, R                  # noqa: E402


class Still:
    grounded, cling, anchor_end, forces = False, None, None, {}


def pinned_web(wv, x1, y1, x2, y2):
    a, b = W.Node(x1, y1, W.End(x1, y1)), W.Node(x2, y2, W.End(x2, y2))
    wv.nodes += [a, b]
    s = W.Strand(a, b, math.hypot(x2 - x1, y2 - y1))
    wv.strands.append(s)
    return s


class Slack(unittest.TestCase):
    def test_damped_spring(self):
        wv, world = W.Weaver(), World([(0, 0, 2000, 1000)])
        s = pinned_web(wv, 100, 100, 300, 100)
        s.slack_v = 0.5
        trace = []
        for _ in range(200):
            wv.update_slack()
            trace.append(s.slack)
        signs = [t > 0 for t in trace[:40] if t]
        self.assertTrue(any(signs) and not all(signs))           # it oscillates
        self.assertLessEqual(max(abs(t) for t in trace), 1.0)
        self.assertEqual(trace[-1], 0.0)                          # and settles

    def test_jump_pluck_is_strongest_near_the_first_end(self):
        wv = W.Weaver()
        s = pinned_web(wv, 100, 100, 300, 100)
        wv.jump_pluck(('webs', 's%d' % s.id), 150, 100)
        self.assertAlmostEqual(s.slack_v, 0.75)                   # (cl - d) / cl, d = 50 of 200
        self.assertTrue(s.pluck)

    def test_note_waits_for_the_next_slack_update(self):
        wv = W.Weaver()
        s = pinned_web(wv, 100, 100, 300, 100)
        wv.pluck_key(('webs', 's%d' % s.id), 0.025)
        self.assertFalse(s.note_due)
        wv.update_slack()
        self.assertTrue(s.note_due and not s.pluck)


class Rope(unittest.TestCase):
    def test_wobble_shape(self):
        pts = W.rope_points(0, 100, 200, 100, 1.0)
        self.assertEqual(pts[0], (0, 100))
        self.assertAlmostEqual(pts[-1][0], 200)
        self.assertAlmostEqual(pts[-1][1], 100, places=9)
        dev = max(abs(p[1] - 100) for p in pts)
        self.assertGreater(dev, 10)
        self.assertLessEqual(dev, 32 + 1e-9)                      # min(len / 5, 32) * slack
        small = max(abs(p[1] - 100) for p in W.rope_points(0, 100, 200, 100, 0.1))
        self.assertLess(small, 4)

    def test_only_twenty_webs_wobble(self):
        wv = W.Weaver()
        for i in range(25):
            pinned_web(wv, 0, i * 10, 100, i * 10).slack = 0.5
        segs = wv.draw_segments()
        self.assertEqual(len(segs) - 20 * len(W.rope_points(0, 0, 100, 0, 0.5)[1:]), 5)

    def test_fade_alpha_curve(self):
        wv = W.Weaver()
        s = pinned_web(wv, 0, 0, 100, 0)
        s.fade = W.FADE_TIME // 2
        self.assertAlmostEqual(wv.fading_lines()[0][4], 0.75)    # 1 - (1 - 0.5)^2


class Note(unittest.TestCase):
    def setUp(self):
        self.mx = AU.Mixer()
        self.mx.add(AU.PLUCK, np.full(44100, 0.5, np.float32))
        self.sfx = AU.Sfx(self.mx, random.Random(0))
        self.wv = W.Weaver()
        self.s = pinned_web(self.wv, 100, 100, 250, 100)          # length 150: ratio 0.5

    def test_pluck_plays_a_tuned_note_that_follows_the_web(self):
        s = self.s
        s.slack_v = 0.4
        s.pluck = True
        self.wv.update_slack()
        self.sfx.web_notes(self.wv.strands, (0, 0))
        v = s.note
        self.assertEqual(v.name, AU.PLUCK)
        self.assertAlmostEqual(v.pitch, m.get_pitch_in_tune(0.5))
        self.assertAlmostEqual(v.gain, min(1.0, s.avg_slack_v * 2))
        s.b.x = 400                                               # stretched: the note bends up, smoothly
        target = m.get_pitch_in_tune((75 / 150) * (300 / 150))
        self.sfx.web_notes(self.wv.strands, (0, 0))
        self.assertAlmostEqual(v.pitch, 0.49 + (target - 0.49) * 0.25)
        self.assertLessEqual(v.gain, 0.5 + 1e-9)

    def test_replucking_fades_the_old_note(self):
        for _ in range(2):
            self.s.pluck = True
            self.s.slack_v = 0.3
            self.wv.update_slack()
            self.sfx.web_notes(self.wv.strands, (0, 0))
        old = [v for v in self.mx.voices if v is not self.s.note]
        self.assertEqual(len(old), 1)
        self.assertIsNotNone(old[0].release)
        self.mx.render(44100 // 10)                               # 50 / ratio = 100 ms
        self.assertNotIn(old[0], self.mx.voices)
        self.assertIn(self.s.note, self.mx.voices)


class SpiderOnWeb(unittest.TestCase):
    def test_walking_on_a_web_plucks_it(self):
        world = World([(0, 0, 2000, 1000)])
        sp = Spider(world, x=200, y=300)
        s = pinned_web(sp.weaver, 50, 400, 600, 400)
        sp.weaver.step(sp, Input(), world)
        inp = Input()
        for _ in range(90):
            sp.step(Input())
        self.assertTrue(sp.grounded and sp.ground_id[0] == 'webs')
        inp.hm = 1
        plucked = 0
        for _ in range(60):
            sp.step(inp)
            plucked += sum(1 for st in sp.weaver.strands if st.note_due)
        self.assertGreater(plucked, 3)


if __name__ == '__main__':
    unittest.main()
