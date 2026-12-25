"""Sound effects: the mixer (pitch, gain, pan) and the recovered SFX rules. No audio device or assets needed."""
import os
import random
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'sim'))
from desktop import audio as AU                              # noqa: E402
from desktop.colliders import World                          # noqa: E402
from desktop.spider import Spider, Input, R                  # noqa: E402


def fake_mixer():
    mx = AU.Mixer()
    for name in AU.Sfx(mx).all_names():
        mx.add(name, np.full(4410, 0.5, np.float32), volume=0.5 if name in ('aThwip2', 'aThwip3') else 1.0)
    return mx


class FakeSpider:
    def __init__(self, **kw):
        self.x, self.y = 100.0, 100.0
        self.footsteps, self.fired, self.impact, self.impact_at = [], False, 0.0, None
        self.__dict__.update(kw)


class Mixer(unittest.TestCase):
    def test_pitch_resamples(self):
        for pitch, frames in ((1.0, 1000), (2.0, 500), (0.5, 2000)):
            mx = AU.Mixer()
            mx.add('s', np.ones(1001, np.float32))
            mx.play('s', pitch=pitch)
            out = mx.render(3000)
            self.assertAlmostEqual(int((out[:, 0] > 0).sum()), frames, delta=1)
            self.assertEqual(mx.voices, [])

    def test_gain_volume_pan_and_limit(self):
        mx = AU.Mixer()
        mx.add('s', np.ones(100, np.float32), volume=0.5)
        mx.play('s', gain=0.8, pan=1.0)                          # hard right
        out = mx.render(10)
        self.assertAlmostEqual(float(out[0, 0]), 0.0)
        self.assertAlmostEqual(float(out[0, 1]), 0.4, places=5)
        for _ in range(5):
            mx.play('s', gain=1.0)
        self.assertLessEqual(float(mx.render(10).max()), 1.0)    # clipped, never wraps

    def test_voices_continue_across_buffers(self):
        mx = AU.Mixer()
        ramp = np.arange(100, dtype=np.float32) / 100
        mx.add('s', ramp)
        mx.play('s')
        a = mx.render(40)[:, 0]
        b = mx.render(40)[:, 0]
        np.testing.assert_allclose(np.concatenate([a, b]), ramp[:80], atol=1e-6)

    def test_render_bytes_is_stereo_int16(self):
        mx = AU.Mixer()
        self.assertEqual(len(mx.render_bytes(256)), 256 * 4)

    def test_loads_wav(self):
        import tempfile
        import wave
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, 'audio'))
        with wave.open(os.path.join(d, 'audio', 'aThwip2.wav'), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes((np.full(10, 16384, '<i2')).tobytes())
        mx = AU.Mixer()
        self.assertEqual(AU.load_sounds(mx, d, ['aThwip2', 'aMissing']), ['aThwip2'])
        np.testing.assert_allclose(mx.sounds['aThwip2'][0], 0.5)


class Rules(unittest.TestCase):
    def setUp(self):
        self.mx = fake_mixer()
        self.sfx = AU.Sfx(self.mx, random.Random(1))

    def test_footstep_delay_and_gain(self):
        played = []
        for i in range(12):                                     # a foot lands every step
            n = len(self.mx.voices)
            self.sfx.step(FakeSpider(footsteps=[(100, 110, 0.05)]))
            if len(self.mx.voices) > n:
                played.append(i)
        self.assertEqual(played, [0, 4, 8])                     # footstep_delay = 4 frames
        v = self.mx.voices[0]
        self.assertIn(v.name, AU.FOOTSTEPS)
        self.assertAlmostEqual(v.gl + v.gr, 2 * 0.15, delta=0.1)    # clamp(speed, 0.15, 1)

    def test_web_shot_not_retriggered_while_playing(self):
        self.sfx.step(FakeSpider(fired=True))
        self.sfx.step(FakeSpider(fired=True))
        self.assertEqual(len(self.mx.voices), 1)
        v = self.mx.voices[0]
        self.assertIn(v.name, AU.WEB_SHOT)
        self.assertTrue(0.9 <= v.step <= 1.1)
        self.mx.render(10000)                                    # finished
        self.sfx.step(FakeSpider(fired=True))
        self.assertEqual(len(self.mx.voices), 1)

    def test_impact_gain(self):
        self.sfx.step(FakeSpider(impact=3.0))                   # |dv| > 1 but the player's gain is 0 below 4
        self.assertEqual(self.mx.voices, [])
        self.sfx.step(FakeSpider(impact=9.0, impact_at=(100, 108)))
        v = self.mx.voices[0]
        self.assertIn(v.name, AU.IMPACT_SOFT)                   # ordinary ground
        self.assertAlmostEqual(max(v.gl, v.gr), 0.5, places=5)  # clamp((9 - 4) / 10, 0, 1)

    def test_snap_pitch_follows_length(self):
        from desktop.webs import End, Strand
        s = Strand(End(0, 0), End(150, 0))
        self.sfx.step(FakeSpider(), [('snap', s, 'jerk')])
        v = self.mx.voices[0]
        self.assertEqual(v.name, AU.WEB_SNAP)
        self.assertAlmostEqual(v.step, 0.5)                     # clamp(1 / (150 / 75), 0.01, 100)

    def test_mute(self):
        self.sfx.muted = True
        self.sfx.step(FakeSpider(fired=True, impact=20.0, footsteps=[(1, 1, 1)]))
        self.assertEqual(self.mx.voices, [])


class SpiderSounds(unittest.TestCase):
    def test_walking_plays_footsteps(self):
        mx = fake_mixer()
        sfx = AU.Sfx(mx, random.Random(2))
        sp = Spider(World([(0, 0, 2000, 400)]), x=100, y=400 - R)
        inp = Input()
        inp.hm = 1
        names = []
        for _ in range(120):
            n = len(mx.voices)
            sp.step(inp)
            sfx.step(sp)
            names += [v.name for v in mx.voices[n:]]
        self.assertGreater(len(names), 5)
        self.assertTrue(all(n in AU.FOOTSTEPS for n in names))

    def test_hard_landing_thumps_once(self):
        mx = fake_mixer()
        sfx = AU.Sfx(mx, random.Random(3))
        sp = Spider(World([(0, 0, 2000, 1000)]), x=500, y=100)
        names = []
        for _ in range(240):
            n = len(mx.voices)
            sp.step(Input())
            sfx.step(sp)
            names += [v.name for v in mx.voices[n:]]
        thumps = [n for n in names if n in AU.IMPACT_SOFT]
        self.assertEqual(len(thumps), 1)


if __name__ == '__main__':
    unittest.main()
