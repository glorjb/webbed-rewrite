"""Saved settings, start with Windows, and saved webs."""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'sim')]

from desktop import settings as ST  # noqa: E402
from desktop import webs as W  # noqa: E402
from desktop import webstore  # noqa: E402
from desktop.colliders import World, platform  # noqa: E402
from desktop.spider import R, Input, Spider  # noqa: E402

TOKENS = {'windows': '7:100', 'uia:42': '7:100', 'browser:3': '9:5'}


def token(source, cid):
    return TOKENS.get(source)


def world(left=300, top=200):
    w = World([(0, 0, 1000, 600)])
    w.set_source('windows', [platform('42.t', 'windows', left, top, left + 300, top)])
    return w


def web(w, ends, strands):
    """A weaver with nodes [(x, y, key, 'free' or None)] joined by strands [(i, j)]."""
    wv = W.Weaver()
    for x, y, key in ends:
        wv.nodes.append(W.Node(x, y, None if key == 'free' else W.End(x, y, key, w)))
    for i, j in strands:
        wv.strands.append(W.Strand(wv.nodes[i], wv.nodes[j]))
    return wv


def through_json(data):
    return json.loads(json.dumps(data))


class Settings(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, 'sub', 'settings.json')

    def write(self, text):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write(text)

    def test_defaults_then_saved_values(self):
        s = ST.Settings(self.path)
        self.assertEqual(s.values, ST.DEFAULTS)
        self.assertFalse(os.path.exists(self.path))                # nothing written until something changes
        s.set('volume', 0.4)
        s.set('mute', True)
        again = ST.Settings(self.path)
        self.assertEqual((again['volume'], again['mute'], again['scale']), (0.4, True, 3.0))

    def test_damaged_or_odd_files_fall_back(self):
        for text in ('', '{"scale": 3', '[1, 2]', '{"scale": "big", "mute": 1, "volume": NaN, "other": 5}'):
            self.write(text)
            self.assertEqual(ST.Settings(self.path).values, ST.DEFAULTS, text)
        self.write('{"scale": 99, "volume": -3}')
        s = ST.Settings(self.path)
        self.assertEqual((s['scale'], s['volume']), (ST.SCALE_MAX, 0.0))

    def test_autostart_entry(self):
        import winreg
        key = r'Software\DesktopPlaygroundTest'                    # never the real Run key
        self.addCleanup(lambda: winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key))
        self.assertFalse(ST.autostart_enabled(key))
        self.assertTrue(ST.set_autostart(True, key))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            cmd = winreg.QueryValueEx(k, ST.RUN_NAME)[0]
        self.assertTrue(cmd.endswith('start.pyw"'))
        self.assertTrue(all(os.path.exists(p) for p in cmd.split('"')[1::2]))
        self.assertFalse(ST.set_autostart(False, key))
        self.assertFalse(ST.set_autostart(False, key))             # already off: no error


class SavedWebs(unittest.TestCase):
    def back(self, webs, w, K=3.0, force=False):
        wv = W.Weaver()
        done = [webstore.restore(v, wv, w, K, token, force) for v in through_json(webs)]
        return wv, done

    def test_round_trip_and_the_moved_window(self):
        w = world()
        wv = web(w, [(100, 0, 'edge'), (350, 200, ('windows', '42.t')), (220, 120, 'free'), (0, 300, 'edge')],
                 [(0, 2), (2, 1), (2, 3)])
        saved = webstore.snapshot(wv, w, 3.0, token)
        self.assertEqual(len(saved), 1)
        got, done = self.back(saved, world(left=340, top=260))     # the window was moved in between
        self.assertEqual(done, [True])
        self.assertEqual(len(got.strands), 3)
        self.assertEqual(len(got.nodes), 4)                        # shared nodes stay shared
        pts = sorted((round(n.x), round(n.y)) for n in got.nodes)
        self.assertEqual(pts, [(0, 300), (100, 0), (220, 120), (390, 260)])
        for a, b in zip(wv.strands, got.strands):
            self.assertAlmostEqual(a.length, b.length, places=2)

    def test_separate_webs_wait_separately(self):
        w = world()
        wv = web(w, [(100, 0, 'edge'), (0, 100, 'edge'), (900, 0, 'edge'), (350, 200, ('windows', '42.t'))],
                 [(0, 1), (2, 3)])
        saved = webstore.snapshot(wv, w, 3.0, token)
        empty = World([(0, 0, 1000, 600)])                         # the window is not there (yet)
        got, done = self.back(saved, empty)
        self.assertEqual(done, [True, False])
        self.assertEqual(len(got.strands), 1)
        got, done = self.back(saved, empty, force=True)
        self.assertEqual(done, [True, True])
        self.assertEqual(sum(n.end is None for n in got.nodes), 1)     # that end hangs loose now

    def test_never_attaches_to_a_different_window_with_the_same_handle(self):
        w = world()
        saved = webstore.snapshot(web(w, [(900, 0, 'edge'), (350, 200, ('windows', '42.t'))], [(0, 1)]), w, 3.0, token)
        wv = W.Weaver()
        self.assertFalse(webstore.restore(saved[0], wv, w, 3.0, lambda s, c: '8:200'))
        self.assertEqual(wv.strands, [])

    def test_places_in_apps_and_pages(self):
        for src, scroll_now, want in (('uia:42', 0.0, 150), ('browser:3', 0.0, 190), ('browser:3', 40.0, 150)):
            w = world()
            w.frames[src] = (100.0, 100.0, 0.0, 40.0)              # scrolled 40 px down
            wv = W.Weaver()
            wv.nodes = [W.Node(150, 150, W.End(150, 150, (src, 'e1'), w)), W.Node(500, 0, W.End(500, 0))]
            wv.strands = [W.Strand(*wv.nodes)]
            saved = webstore.snapshot(wv, w, 3.0, token)
            w2 = world()
            self.assertFalse(self.back(saved, w2)[1][0])           # the page has not been read yet
            # an app's offset counts from the start of the run, a page's is the real scroll position
            w2.frames[src] = (100.0, 100.0, 0.0, scroll_now)
            got, done = self.back(saved, w2)
            self.assertTrue(done[0])
            self.assertAlmostEqual(got.nodes[0].y, want, places=2, msg=src)

    def test_same_place_on_the_screen_at_another_scale(self):
        w = world()
        wv = web(w, [(100, 0, 'edge'), (0, 300, 'edge')], [(0, 1)])
        w2 = World([(0, 0, 500, 300)])                             # the same screen at twice the scale
        got, _ = self.back(webstore.snapshot(wv, w, 3.0, token), w2, K=6.0)
        self.assertEqual([(n.x, n.y) for n in got.nodes], [(50, 0), (0, 150)])
        self.assertAlmostEqual(got.strands[0].length, wv.strands[0].length / 2, places=2)

    def test_what_is_not_saved(self):
        w = world()
        wv = web(w, [(100, 0, 'edge'), (0, 100, 'edge'), (300, 100, 'free'), (500, 0, 'edge')], [(0, 1), (2, 3)])
        wv.strands[1].fade = 60                                    # a cut piece fading out
        wv.a = W.Node(5, 5, W.End(5, 5))                           # a strand being woven
        wv.nodes.append(wv.a)
        saved = webstore.snapshot(wv, w, 3.0, token)
        self.assertEqual([len(v['strands']) for v in saved], [1])
        self.assertEqual(webstore.snapshot(W.Weaver(), w, 3.0, token), [])

    def test_a_web_with_nothing_left_to_hang_on_is_dropped(self):
        w = world()
        saved = webstore.snapshot(web(w, [(990, 0, 'edge'), (990, 500, 'edge')], [(0, 1)]), w, 3.0, token)
        got, done = self.back(saved, World([(0, 0, 500, 600)]), force=True)      # that monitor is gone
        self.assertEqual((done, got.strands, got.nodes), ([True], [], []))

    def test_damaged_files_are_ignored(self):
        w = world()
        good = webstore.snapshot(web(w, [(100, 0, 'edge'), (0, 100, 'edge')], [(0, 1)]), w, 3.0, token)[0]
        bad = [{}, {'nodes': 5, 'strands': []}, {'nodes': good['nodes'], 'strands': [[0, 9, 10]]},
               {'nodes': [dict(good['nodes'][0], x=float('nan')), good['nodes'][1]], 'strands': good['strands']},
               {'nodes': good['nodes'], 'strands': [[0, 1, float('inf')]]},
               {'nodes': [dict(good['nodes'][0], end={'on': 3})], 'strands': []}]
        got, done = self.back(bad + [good], w)
        self.assertTrue(all(done))
        self.assertEqual(len(got.strands), 1)
        for data in (None, [], {'version': 99, 'webs': [good]}, {'version': 1, 'webs': 'x'}):
            self.assertEqual(webstore.load(data), [])
        self.assertEqual(webstore.load({'version': 1, 'webs': [good, 3]}), [good])

    def test_a_restored_web_holds_and_can_be_walked(self):
        w = world()
        wv = web(w, [(0, 400, 'edge'), (1000, 400, 'edge')], [(0, 1)])
        got, _ = self.back(webstore.snapshot(wv, w, 3.0, token), w)
        sp = Spider(w, x=500, y=400 - R - 5, weaver=got)
        for _ in range(180):
            sp.step(Input())
        self.assertEqual(len(got.strands), 1)
        self.assertLess(abs(sp.y - 400), 30)                       # it stands on the strand
        self.assertEqual(webstore.snapshot(got, w, 3.0, token), webstore.snapshot(wv, w, 3.0, token))


if __name__ == '__main__':
    unittest.main()
