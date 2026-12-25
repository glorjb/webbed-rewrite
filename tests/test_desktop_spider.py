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
        self.assertEqual(sp.anchor_end.key, ('test', 'a'))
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


class BrowserMapping(unittest.TestCase):
    """CSS px (viewport-relative) -> physical desktop px -> game px; viewport matching; occlusion clipping."""
    def setUp(self):
        from desktop import browser_bridge as BB
        self.BB = BB
        self.tops = [{'hwnd': 1, 'rect': (100, 50, 1100, 850), 'class': 'Chrome_WidgetWin_1', 'maximized': False,
                      'tool': False},
                     {'hwnd': 2, 'rect': (-1920, -464, 0, 616), 'class': 'Chrome_WidgetWin_1', 'maximized': True,
                      'tool': False}]
        # page area of window 1 on the 150 % monitor: 960 x 600 physical at (120, 200)
        self.vps = [{'top': 1, 'z': 0, 'rect': (120, 200, 1080, 800)},
                    {'top': 2, 'z': 1, 'rect': (-1920, -380, 0, 616)}]

    def msg(self, els, dpr=1.5, visible=True):
        return {'type': 'geom', 'tab': 5, 'visible': visible, 'vw': 640, 'vh': 400, 'dpr': dpr, 'sx': 70, 'sy': 30,
                'els': els}

    def test_match_by_physical_viewport_size(self):
        self.assertEqual(self.BB.match_viewport(self.msg([]), self.vps, self.tops)['top'], 1)
        self.assertIsNone(self.BB.match_viewport(self.msg([], visible=False), self.vps, self.tops))
        self.assertIsNone(self.BB.match_viewport(self.msg([], dpr=1.0), self.vps, self.tops))   # 640x400 nowhere

    def test_css_to_physical_to_game(self):
        # element at CSS (100, 50) size 200 x 40, dpr 1.5: physical x 120+150..120+450, y 200+75 = 275
        cols = self.BB.colliders_for(5, self.msg([[9, 1, 100, 50, 200, 40]]), self.vps[0], [], scale=3.0)
        top = [c for c in cols if c.kind == 'platform'][0]
        self.assertEqual(top.source, 'browser:5')
        for got, want in zip(top.geom, (270 / 3, 275 / 3, 570 / 3, 275 / 3)):
            self.assertAlmostEqual(got, want)
        bottom = [c for c in cols if c.kind == 'anchor'][0]
        self.assertAlmostEqual(bottom.geom[1], (200 + 90 * 1.5) / 3)

    def test_clipped_to_page_area_and_by_covering_windows(self):
        cols = self.BB.colliders_for(5, self.msg([[9, 1, -50, 50, 800, 40]]), self.vps[0], [], scale=1.0)
        top = [c for c in cols if c.kind == 'platform'][0]
        self.assertEqual((top.geom[0], top.geom[2]), (120, 1080))                # clipped to the page area
        cover = (400, 100, 600, 500)                                              # a window above, over y=275
        cols = self.BB.colliders_for(5, self.msg([[9, 1, 0, 50, 640, 40]]), self.vps[0], [cover], scale=1.0)
        tops = sorted((c.geom[0], c.geom[2]) for c in cols if c.kind == 'platform')
        self.assertEqual(tops, [(120, 400), (600, 1080)])

    def test_scrolling_moves_platforms_and_the_spider_rides(self):
        w = C.World([(0, 0, 800, 500)])
        src = self.BB.BrowserSource(w, 1.0, server=self.BB.BridgeServer(port=0))
        vp = [{'top': 1, 'z': 0, 'rect': (0, 0, 800, 500)}]
        tops = [dict(self.tops[0], rect=(0, 0, 800, 500))]
        m = {'type': 'geom', 'tab': 3, 'visible': True, 'vw': 800, 'vh': 500, 'dpr': 1.0, 'sx': 0, 'sy': 0,
             'els': [[4, 1, 200, 300, 200, 50]]}
        src.server.feed(m)
        src.update(tops, vp)
        sp = Spider(w, x=300, y=280)
        settle(sp, Input())
        self.assertEqual(sp.ground_id[0], 'browser:3')
        for k in range(10):                                                       # page scrolls down 5 px per frame
            src.server.feed(dict(m, els=[[4, 1, 200, 300 - 5 * (k + 1), 200, 50]]))
            src.update(tops, vp)
            sp.step(Input())
        self.assertAlmostEqual(sp.y, 250 - R, delta=0.5)
        src.server.feed({'type': 'gone', 'tab': 3})
        src.update(tops, vp)
        settle(sp, Input(), 120)
        self.assertEqual(sp.ground_id, 'floor')


class OperaAndUIA(unittest.TestCase):
    def test_page_area_guessed_from_client_rect_without_render_widget(self):
        from desktop import browser_bridge as BB
        tops = [{'hwnd': 7, 'rect': (0, 0, 2560, 1600), 'class': 'Chrome_WidgetWin_1', 'maximized': True,
                 'tool': False}]
        msg = {'visible': True, 'vw': 1660, 'vh': 980, 'dpr': 1.5, 'sx': 0, 'sy': 0}
        # Opera GX: no Chrome_RenderWidgetHostHWND; client 2560 x 1600, sidebar on the left, toolbars on top
        vp = BB.match_viewport(msg, [], tops, clients={0: (0, 0, 2560, 1600)})
        self.assertEqual(vp['rect'], (2560 - 2490, 1600 - 1470, 2560, 1600))
        self.assertTrue(vp['guessed'])
        # an exact page area (render widget or UI Automation document) wins over the guess
        exact = [{'top': 7, 'z': 0, 'rect': (64, 128, 2554, 1598)}]
        self.assertEqual(BB.match_viewport(msg, exact, tops, clients={0: (0, 0, 2560, 1600)})['rect'], exact[0]['rect'])

    def test_uia_classification_ported_from_desktop_dude(self):
        from desktop import uia_source as U
        win = (0, 0, 1600, 1000)
        self.assertEqual(U.classify(U.BUTTON, 10, 10, 110, 46, win), 'button')
        self.assertIsNone(U.classify(U.BUTTON, 10, 10, 20, 20, win))                 # too small
        self.assertEqual(U.classify(U.IMAGE, 0, 0, 360, 200, win), 'image')          # a thumbnail
        self.assertEqual(U.classify(U.HYPERLINK, 0, 0, 300, 180, win), 'box')        # a link card
        self.assertIsNone(U.classify(U.HYPERLINK, 0, 0, 80, 20, win))                # a text link
        self.assertEqual(U.classify(U.GROUP, 100, 100, 1060, 640, win), 'media')     # a video player
        self.assertIsNone(U.classify(U.GROUP, 0, 0, 1600, 900, win))                 # the whole window

    def test_uia_elements_follow_their_window_scroll_and_are_clipped(self):
        from desktop import uia_source as U
        res = {'rect': (100, 100, 900, 700), 'els': [('image', 200, 300, 400, 420)], 'scroll': 0.0}
        cols = U.colliders_for_window(5, res, (150, 120, 950, 720), [], 1.0)       # window moved by (+50, +20)
        top = [c for c in cols if c.kind == 'platform'][0]
        self.assertEqual(top.geom, (252.0, 320.0, 448.0, 320.0))                   # 2 px inset, like Desktop Dude
        self.assertEqual(top.source, 'uia:5')
        # scrolled by 40 px: same page-relative key, so a spider standing on it rides along
        res2 = {'rect': (100, 100, 900, 700), 'els': [('image', 200, 260, 400, 380)], 'scroll': 40.0}
        top2 = [c for c in U.colliders_for_window(5, res2, (100, 100, 900, 700), [], 1.0) if c.kind == 'platform'][0]
        top1 = [c for c in U.colliders_for_window(5, res, (100, 100, 900, 700), [], 1.0) if c.kind == 'platform'][0]
        self.assertEqual(top1.cid, top2.cid)
        cols = U.colliders_for_window(5, res, (100, 100, 900, 700), [(250, 0, 350, 400)], 1.0)  # window above
        self.assertEqual(sorted(c.geom[:3:2] for c in cols if c.kind == 'platform'), [(202.0, 250.0), (350.0, 398.0)])

class VisualCheck(unittest.TestCase):
    """Only edges the screen actually shows become surfaces."""
    def img(self):
        import numpy as np
        im = np.full((100, 300, 4), 240, np.uint8)            # light page background
        im[40:80, 50:150, :3] = 30                             # an image / filled button: dark block from y=40
        im[40, 180:280, :3] = 120                              # bordered card on the same background: 1 px line
        im[60:63, 200:260:4, :3] = 0                           # some text inside the card (not at the edge)
        return im

    def test_filled_block_edge_is_visible_and_trimmed(self):
        from desktop import vision as V
        self.assertEqual(V.edge_span(self.img(), 40, 160, 40), (10, 110, 0))   # reported wider than drawn: trimmed
        self.assertEqual(V.edge_span(self.img(), 40, 160, 36), (10, 110, 4))   # reported 4 px too high: snapped

    def test_bordered_card_edge_is_visible(self):
        from desktop import vision as V
        self.assertEqual(V.edge_span(self.img(), 180, 280, 40)[:2], (0, 100))

    def test_text_line_without_edge_is_rejected(self):
        from desktop import vision as V
        self.assertIsNone(V.edge_span(self.img(), 180, 280, 60))            # top of a text line inside the card
        self.assertIsNone(V.edge_span(self.img(), 10, 45, 20))              # plain background

    def test_unverified_edges_wait_and_verified_ones_are_trimmed(self):
        from desktop import vision as V
        im = self.img()
        chk = V.VisualCheck(lambda l, t, r, b: im[max(0, t):b, max(0, l):r])     # region of the fake screen
        cols = [C.platform('a', 'uia:1', 40, 40, 160, 40), C.platform('b', 'uia:1', 10, 20, 45, 20)]
        kept, cands = V.filter_colliders(cols, chk, 1.0)
        self.assertEqual(kept, [])                               # nothing checked yet: not solid
        self.assertEqual(len(cands), 2)
        chk.set_candidates(cands)
        chk._check_once()
        self.assertEqual(V.filter_colliders(cols, chk, 1.0)[0], [])   # seen once: not confirmed yet
        chk._check_once()
        kept, _ = V.filter_colliders(cols, chk, 1.0)
        self.assertEqual([(c.cid, c.geom) for c in kept], [('a', (50.0, 40.0, 150.0, 40.0))])

    def test_screen_edges_find_pictures_not_words(self):
        import numpy as np
        from desktop import vision as V
        im = np.full((200, 600, 4), 240, np.uint8)
        im[100:160, 100:400, :3] = 30                                  # a 300 px picture
        for x in range(420, 560, 12):
            im[50:62, x:x + 8, :3] = 0                                 # a word
        self.assertEqual([e[:3] for e in V.screen_edges(im)], [(99, 100, 400), (159, 100, 400)])
        moved = [(y + 40, s, e, st) for y, s, e, st in V.screen_edges(im)]     # video content between captures
        self.assertEqual(V.stable(V.screen_edges(im), moved), [])
        self.assertEqual(len(V.stable(V.screen_edges(im), V.screen_edges(im))), 2)


class VisualRects(unittest.TestCase):
    """Objects = visible outlines (two sides + top or bottom); text never forms one; video content is not a surface."""
    def page(self):
        import numpy as np
        im = np.full((400, 800, 4), 30, np.uint8)               # dark page
        im[50:200, 100:400, :3] = 200                           # a thumbnail
        im[250:330, 500:700, :3] = 200                          # a card...
        im[320:330, 500:700, :3] = 30                           # ...whose bottom blends into the background
        for x in range(450, 760, 14):
            im[60:72, x:x + 9, :3] = 250                        # a line of text
        return im

    def test_pictures_found_text_ignored(self):
        from desktop import vision as V
        rects = sorted(V.find_rects(self.page()))
        self.assertEqual(len(rects), 2)
        for got, want in zip(rects, [(100, 50, 400, 200), (500, 250, 700, 320)]):
            for g, w2 in zip(got, want):
                self.assertLessEqual(abs(g - w2), 3)

    def test_rectangles_inside_a_playing_video_are_dropped(self):
        import numpy as np
        from desktop import vision as V
        a = np.full((400, 800, 4), 30, np.uint8)
        a[40:360, 60:740, :3] = 90                              # video player
        a[100:200, 100:300, :3] = 220                           # a panel inside the video
        b = a.copy()
        b[220:340, 320:720, :3] = 180                           # next frame: the picture changed
        class Cache:
            def __init__(self):
                self.f = None
            def frame(self, device):
                return self.f
        cache = Cache()
        det = V.RectDetector(cache, [{'device': 'm', 'rect': (0, 0, 800, 400)}])
        cache.f = (1, (0, 0, 800, 400), a)
        det._once()
        cache.f = (2, (0, 0, 800, 400), b)
        det._once()
        rects = det.snapshot()
        self.assertTrue(any(abs(q[0] - 60) <= 3 and abs(q[1] - 40) <= 3 for q in rects))    # the player frame
        self.assertFalse(any(abs(q[0] - 100) <= 3 and abs(q[1] - 100) <= 3 for q in rects)) # not the panel


class Weaving(unittest.TestCase):
    """The game's web model: straight strands between nodes; free junction nodes where webs meet; recovered tension."""
    def weave(self, sp, a, b, frames=20):
        i = Input()
        i.weave, i.aim = True, a
        settle(sp, i, frames)
        i.weave, i.aim = False, b
        settle(sp, i, frames)
        return sp.weaver.strands

    def fixed(self, wv, ax, ay, bx, by):
        from desktop.webs import Node, End
        a, b = Node(ax, ay, End(ax, ay)), Node(bx, by, End(bx, by))
        wv.nodes += [a, b]
        return wv.connect(a, b)

    def test_weave_between_two_windows_follow_and_hang_free(self):
        w = world(boxes={1: (100, 200, 300, 500), 2: (500, 200, 700, 500)})
        sp = Spider(w, x=400, y=489)
        settle(sp, Input())
        strands = self.weave(sp, (300, 250), (500, 250))
        self.assertEqual(len(strands), 1)
        st = strands[0]
        self.assertEqual((st.a.end.key, st.b.end.key), (('windows', 1), ('windows', 2)))
        w.set_boxes({1: (100, 200, 300, 500), 2: (520, 190, 720, 490)})       # window 2 dragged
        sp.step(Input())
        self.assertAlmostEqual(st.b.x, 520.0, places=3)
        d0 = math.hypot(st.b.x - st.a.x, st.b.y - st.a.y)
        w.set_boxes({1: (100, 200, 300, 500)})                                # closed: that end hangs free
        settle(sp, Input(), 60)
        self.assertIsNone(st.b.end)
        self.assertLess(math.hypot(st.b.x - st.a.x, st.b.y - st.a.y), d0)    # the taut strand pulls it in

    def test_web_onto_a_web_makes_a_junction_that_is_pulled(self):
        w = world()
        sp = Spider(w, x=400, y=489)
        wv = sp.weaver
        self.fixed(wv, 100, 200, 700, 200)                                    # a horizontal strand
        settle(sp, Input())
        self.weave(sp, (400, 200), (10000, 470))                              # A on its middle, B on the right wall
        self.assertEqual(len(wv.strands), 3)                                  # split in two + the new one
        junction = [n for n in wv.nodes if n.end is None]
        self.assertEqual(len(junction), 1)
        j = junction[0]
        new = [st for st in wv.strands if j in (st.a, st.b) and abs(st.a.y - st.b.y) > 100][0]
        far = new.b if new.a is j else new.a
        settle(sp, Input(), 120)
        self.assertGreater(j.y, 200.0)                                        # pulled toward the new web (B is lower)

    def test_crossing_strands_are_joined(self):
        w = world()
        sp = Spider(w, x=400, y=489)
        wv = sp.weaver
        self.fixed(wv, 100, 200, 700, 200)
        self.fixed(wv, 400, 50, 400, 350)                                     # crosses the first
        self.assertEqual(len(wv.strands), 4)
        free = [n for n in wv.nodes if n.end is None]
        self.assertEqual(len(free), 1)
        self.assertAlmostEqual((free[0].x, free[0].y), (400.0, 200.0))

    def test_connectors_sprout_to_nearby_webs(self):
        w = world()
        sp = Spider(w, x=400, y=489)
        wv = sp.weaver
        self.fixed(wv, 100, 200, 700, 200)
        self.fixed(wv, 100, 230, 700, 230)                                    # a second strand 30 px below
        n0 = len(wv.strands)
        settle(sp, Input())
        self.weave(sp, (400, 200), (10000, 470))                              # attach onto the first strand
        self.assertGreater(len(wv.strands), n0 + 2)                           # split + new + a connector
        self.assertTrue(any(15 < abs(st.a.y - st.b.y) and st.current() < 60 for st in wv.strands))   # a short thread

    def test_spider_weight_bends_a_junction(self):
        w = world()
        sp = Spider(w, x=40, y=489)
        wv = sp.weaver
        self.fixed(wv, 100, 300, 700, 300)
        j = wv.split(wv.strands[0], 0.5)                                      # a free junction mid-strand
        settle(sp, Input(), 60)
        rest = j.y
        sp.x, sp.y, sp.vx, sp.vy = 420, 280, 0, 0
        settle(sp, Input(), 120)
        self.assertEqual(sp.ground_id[0], 'webs')
        self.assertGreater(j.y, rest + 3)                                     # half the spider's weight on it

    def test_walk_along_a_strand(self):
        w = world()
        sp = Spider(w, x=400, y=489)
        self.fixed(sp.weaver, 100, 300, 700, 300)
        sp.weaver.step(sp, Input(), w)
        sp.x, sp.y, sp.vx, sp.vy = 300, 280, 0, 0
        settle(sp, Input(), 60)
        self.assertEqual(sp.ground_id[0], 'webs')
        i = Input()
        i.hm = 1
        settle(sp, i, 30)
        x0 = sp.x
        settle(sp, i, 60)
        self.assertAlmostEqual((sp.x - x0) / 60, m.WEBWALK_SPD, delta=0.6)  # webwalk_spd 3 px/step

    def test_ends_on_a_page_survive_scrolling(self):
        w = world()
        w.set_source('uia:7', [C.platform('box.1', 'uia:7', 100, 300, 300, 300)])
        w.frames['uia:7'] = (0.0, 0.0, 0.0, 0.0)
        from desktop.webs import End
        e = End(200, 300, ('uia:7', 'box.1'), w)
        w.set_source('uia:7', [C.platform('box.9', 'uia:7', 100, 260, 300, 260)])
        w.frames['uia:7'] = (0.0, 0.0, 0.0, 40.0)                                   # page scrolled down 40 px
        self.assertTrue(e.update(w))
        self.assertAlmostEqual(e.y, 260.0)
        w.clear_source('uia:7')
        self.assertFalse(e.update(w))

    def test_scroll_shift_correction(self):
        from desktop import uia_source as U
        old = [('image', 100, 300 + 50 * k, 300, 340 + 50 * k) for k in range(6)]
        new = [(k, l, t + 7, r, b + 7) for k, l, t, r, b in old]                     # content 7 px lower
        self.assertEqual(U.scroll_shift(old, new), 7)


class ClimbWrapPull(unittest.TestCase):
    def fixed(self, wv, ax, ay, bx, by):
        from desktop.webs import Node, End
        a, b = Node(ax, ay, End(ax, ay)), Node(bx, by, End(bx, by))
        wv.nodes += [a, b]
        return wv.connect(a, b)

    def window_world(self, rect, key='9.t'):
        w = world()
        l, t, r, b = rect
        w.set_source('windows', [C.platform('9.t', 'windows', l, t, r, t), C.platform('9.b', 'windows', l, b, r, b),
                                 C.Collider('9.l', 'windows', 'anchor', (l, t, l, b)),
                                 C.Collider('9.r', 'windows', 'anchor', (r, t, r, b))])
        w.obstacles = {('windows', key): rect}
        return w

    def test_climb_a_vertical_strand(self):
        w = world()
        sp = Spider(w, x=380, y=489)
        self.fixed(sp.weaver, 400, 60, 400, 480)                      # a vertical strand
        settle(sp, Input())
        i = Input()
        i.jump_pressed, i.hm = True, 1
        sp.step(i)
        i.jump_pressed = False
        for _ in range(30):
            sp.step(i)
            if sp.cling:
                break
        self.assertIsNotNone(sp.cling)                                # grabbed it in the air
        y0 = sp.y
        i = Input()
        i.vm = -1                                                     # climb up
        settle(sp, i, 40)
        self.assertLess(sp.y, y0 - 40 * m.WEBWALK_SPD * 0.9)          # webwalk_spd 3 px/step upward
        self.assertAlmostEqual(sp.x, 400.0 - R, delta=0.5)            # feet on the strand, body on its left side
        settle(sp, Input(), 40)                                       # the turn overshoots, then settles (L878-L880)
        self.assertAlmostEqual(sp.tilt, 90.0, delta=3)               # rotated to stand on it
        i = Input()
        i.jump_pressed = True
        sp.step(i)
        self.assertIsNone(sp.cling)                                   # Space jumps off

    def test_jump_up_through_a_window_bottom_and_stand_inside(self):
        w = self.window_world((200, 300, 600, 460))
        sp = Spider(w, x=400, y=489)
        settle(sp, Input())
        i = Input()
        i.jump_pressed = True                                         # floor at 500, window bottom at 460
        sp.step(i)
        settle(sp, Input(), 120)
        self.assertEqual(sp.ground_id, ('windows', '9.b'))            # inside the window, on its bottom edge

    def test_strand_wraps_round_a_window_corner_and_unwraps(self):
        w = self.window_world((300, 200, 500, 400))
        sp = Spider(w, x=40, y=489)
        wv = sp.weaver
        self.fixed(wv, 250, 150, 550, 300)                            # cuts through the window's top-right
        sp.step(Input())
        wraps = [n for n in wv.nodes if n.wrap]
        self.assertEqual(len(wraps), 1)
        self.assertAlmostEqual((wraps[0].x, wraps[0].y), (501.0, 199.0))   # bent round the top-right corner
        self.assertEqual(len(wv.strands), 2)
        w.obstacles = {('windows', '9.t'): (300, 290, 500, 400)}      # the window moved down out of the way
        w.set_source('windows', [C.platform('9.t', 'windows', 300, 290, 500, 290)])
        sp.step(Input())
        self.assertEqual([n for n in wv.nodes if n.wrap], [])
        self.assertEqual(len(wv.strands), 1)

    def test_webs_pull_the_window_they_hang_on(self):
        w = self.window_world((300, 200, 500, 400))
        sp = Spider(w, x=40, y=489)
        from desktop.webs import Node, End
        a = Node(500, 300, End(500, 300, ('windows', '9.r'), w))
        b = Node(750, 300, End(750, 300))
        sp.weaver.nodes += [a, b]
        sp.weaver.connect(a, b)                                       # spun taut toward the right
        sp.step(Input())
        fx, fy = w.web_pull['9']
        self.assertGreater(fx, 3.0)                                   # pulls the window to the right (N)
        self.assertAlmostEqual(fy, 0.0, delta=0.5)


class Skateboarding(unittest.TestCase):
    def setup(self, width=1600):
        from desktop import skateboard as SK
        w = C.World([(0, 0, width, 500)])
        b = SK.Skateboard(300, 400)
        w.boards = [b]
        sp = Spider(w, x=40, y=489)

        def step(inp):
            if sp.riding is b and b.ground_factor > 0:
                b.apply_force(0, MASS * 10, sp.x, sp.y + 11)
            b.step(w, push_hm=inp.hm if sp.riding is b else 0)
            w.set_source('board', b.colliders())
            sp.step(inp)
        return SK, w, b, sp, step

    def test_board_rests_flat_on_both_wheels(self):
        SK, w, b, sp, step = self.setup()
        for _ in range(120):
            step(Input())
        self.assertAlmostEqual(b.angle, 0.0, delta=0.5)
        self.assertEqual(b.ground_factor, 1.0)
        self.assertAlmostEqual(b.y + SK.WHEELS[0][1] + SK.WHEEL_R, 500.0, delta=0.6)   # wheels on the floor

    def test_ride_push_and_top_speed(self):
        SK, w, b, sp, step = self.setup()
        for _ in range(120):
            step(Input())
        sp.x, sp.y, sp.vx, sp.vy = 300, 450, 0, 0
        for _ in range(60):
            step(Input())
        self.assertIs(sp.riding, b)                                       # landed on the deck: riding
        i = Input()
        i.hm = 1
        for _ in range(60):
            step(i)
        self.assertAlmostEqual(b.vx / 60, SK.MAX_RIDE_SPD, delta=0.4)
        self.assertIs(sp.riding, b)
        self.assertAlmostEqual(sp.vx, b.vx, delta=30)                     # the rider moves with the board

    def test_ollie_kickflip_and_land_back_on(self):
        SK, w, b, sp, step = self.setup()
        for _ in range(120):
            step(Input())
        sp.x, sp.y, sp.vx, sp.vy = 300, 450, 0, 0
        for _ in range(60):
            step(Input())
        i = Input()
        i.jump_pressed = True
        step(i)
        self.assertIsNone(sp.riding)
        self.assertLess(sp.vy, -200)
        i = Input()
        i.trick = True
        step(i)
        self.assertGreater(b.spin, 0)
        for _ in range(150):
            step(Input())
        self.assertAlmostEqual((b.angle + 180) % 360 - 180, 0.0, delta=2.0)   # one full turn, wheels down
        self.assertIs(sp.riding, b)                                       # landed back on it


class Swinging(unittest.TestCase):
    def test_hold_the_weave_strand_and_swing(self):
        w = world()
        sp = Spider(w, x=200, y=489)
        settle(sp, Input())
        i = Input()
        i.jump_pressed = True
        sp.step(i)
        i = Input()
        i.weave, i.aim = True, (400, 0)
        xs, ds = [], []
        for f in range(300):
            i.hm = 1 if (f // 40) % 2 == 0 else -1                     # pump with A / D
            sp.step(i)
            if sp.weaver.rope:
                a = sp.weaver.a
                xs.append(sp.x)
                ds.append(math.hypot(sp.x - a.x, sp.y - a.y))
        rope = sp.weaver.rope
        self.assertIsNotNone(rope)
        self.assertLessEqual(max(ds[30:]), rope + 0.01)                # never farther than the rope
        self.assertGreater(max(xs[100:]) - min(xs[100:]), 100)         # it swings
        i.hm, i.vm = 0, -1
        settle(sp, i, 20)
        self.assertLess(sp.weaver.rope, rope - 50)                     # W reels in
        i = Input()
        i.weave, i.aim = False, (790, 300)
        settle(sp, i, 30)
        self.assertIsNone(sp.weaver.rope)
        self.assertEqual(len(sp.weaver.strands), 1)                    # release still spins the web

    def test_grapple_tows_the_skateboard(self):
        from desktop import skateboard as SK
        w = C.World([(0, 0, 800, 500)])
        b = SK.Skateboard(300, 480)
        w.boards = [b]
        sp = Spider(w, x=300, y=450)

        def step(inp):
            if sp.riding is b and b.ground_factor > 0:
                b.apply_force(0, MASS * 10, sp.x, sp.y + 11)
            b.step(w, push_hm=inp.hm if sp.riding is b else 0)
            w.set_source('board', b.colliders())
            sp.step(inp)
        for _ in range(90):
            step(Input())
        self.assertIs(sp.riding, b)
        i = Input()
        i.grapple, i.aim = True, (790, 470)
        for _ in range(40):
            step(i)
        self.assertIsNotNone(sp.anchor)                                # did not hit its own board
        self.assertIs(sp.riding, b)
        self.assertGreater(b.vx / 60, 3.0)                             # towed toward the wall


class Gait(unittest.TestCase):
    """Ground walking as recovered from draw_spider foot_mode 0 (L518-L625, L864-L869)."""

    def walker(self):
        sp = Spider(world(), x=200, y=500 - R)
        settle(sp, Input(), 30)
        return sp

    def test_idle_feet_stay_planted(self):
        sp = self.walker()
        before = [tuple(l.foot) for l in sp.legs]
        settle(sp, Input(), 60)
        self.assertEqual(before, [tuple(l.foot) for l in sp.legs])
        self.assertTrue(all(l.planted and not l.up for l in sp.legs))

    def test_only_one_gait_group_lifts_at_a_time(self):
        sp = self.walker()
        inp = Input()
        inp.hm = 1
        groups_seen, steps = set(), 0
        for _ in range(240):
            sp.step(inp)
            lifted = {l.group for l in sp.legs if l.up and l.index < 4}
            self.assertLessEqual(len(lifted), 1)                      # L864-L869: one feet_up group among legs 0..3
            groups_seen |= lifted
            steps += len(sp.footsteps)
        self.assertEqual(groups_seen, {0, 1})                         # both groups take turns
        self.assertGreater(steps, 8)                                  # feet land: footstep events for sound

    def test_planted_foot_waits_until_target_is_8px_away(self):
        sp = self.walker()
        leg = sp.legs[0]
        foot = tuple(leg.foot)
        sp.x += 7.0                                                   # target moves < 8 px: foot stays
        sp.animate()
        self.assertEqual(tuple(leg.foot), foot)
        sp.x += 3.0                                                   # now > 8 px: it lifts and heads out
        sp.animate()
        self.assertTrue(any(l.up for l in sp.legs))

    def test_planted_foot_rides_its_surface(self):
        w = world(colliders=[C.platform('p', 'test', 100, 300, 400, 300)])
        sp = Spider(w, x=200, y=300 - R)
        settle(sp, Input(), 30)
        planted = [l for l in sp.legs if l.on and l.on[0] == ('test', 'p')]
        self.assertTrue(planted)
        leg = planted[0]
        fx, fy = leg.foot
        w.set_source('test', [C.platform('p', 'test', 104, 298, 404, 298)])   # the window moved
        sp.animate()
        self.assertAlmostEqual(leg.foot[0], fx + 4, places=6)
        self.assertAlmostEqual(leg.foot[1], fy - 2, places=6)

    def test_drawn_tilt_snaps_to_5_degrees(self):
        sp = self.walker()
        for t, want in ((0.0, 0.0), (2.4, 0.0), (2.6, 5.0), (-7.4, -5.0), (13.0, 15.0)):
            sp.tilt = t
            self.assertEqual(sp.draw_tilt(), want)


class Efficiency(unittest.TestCase):
    """CPU cuts must not change results: the analytic room edge equals per-sample stepping; hidden windows and
    fullscreen monitors are recognised."""

    @staticmethod
    def stepped_edge(w, x0, y0, x1, y1):
        dx, dy = x1 - x0, y1 - y0
        n = max(1, int(math.hypot(dx, dy)))
        for i in range(1, n + 1):
            if not w.inside_room(x0 + dx * i / n, y0 + dy * i / n):
                return x0 + dx * (i - 1) / n, y0 + dy * (i - 1) / n, 'edge'
        return None

    def test_room_edge_matches_sample_stepping(self):
        import random
        rnd = random.Random(7)
        for works in ([(0, 0, 640, 344)], [(0, 0, 640, 344), (640, 0, 1280, 360)],
                      [(0, 0, 640, 344), (640, -100, 1100, 300)], [(0, 0, 640, 344), (100, 344, 500, 600)]):
            w = C.World(works)
            for _ in range(1500):
                r = rnd.choice(works)
                x0, y0 = rnd.uniform(r[0], r[2]), rnd.uniform(r[1], r[3])
                a, L = rnd.uniform(0, 2 * math.pi), rnd.choice([5, 60, 400, 1000])
                x1, y1 = x0 + math.cos(a) * L, y0 + math.sin(a) * L
                old, new = self.stepped_edge(w, x0, y0, x1, y1), w.raycast(x0, y0, x1, y1)
                self.assertEqual(old is None, new is None, (works, x0, y0, x1, y1))
                if old:
                    self.assertAlmostEqual(old[0], new[0], places=6)
                    self.assertAlmostEqual(old[1], new[1], places=6)

    def test_room_edge_crosses_into_neighbouring_monitor(self):
        w = C.World([(0, 0, 640, 344), (640, 0, 1280, 360)])
        hit = w.raycast(100, 200, 1300, 200)
        self.assertEqual(hit[2], 'edge')
        self.assertAlmostEqual(hit[0], 1279.0, delta=1.0)               # went through the seam to the far edge

    def test_collider_before_room_edge_wins(self):
        w = world(colliders=[C.platform('p', 'test', 300, 100, 300, 300)])
        hit = w.raycast(100, 200, 900, 200)
        self.assertEqual(hit[2], ('test', 'p'))
        self.assertAlmostEqual(hit[0], 300.0, places=6)

    def test_fully_covered_window_is_skipped(self):
        from desktop.uia_source import fully_covered
        self.assertTrue(fully_covered((100, 100, 300, 300), [(0, 0, 400, 400)]))
        self.assertFalse(fully_covered((100, 100, 500, 300), [(0, 0, 400, 400)]))
        self.assertFalse(fully_covered((100, 100, 300, 300), []))

    def test_fullscreen_detection(self):
        from desktop.winenv import fullscreen_on
        mons = [{'rect': (0, 0, 1920, 1080), 'work': (0, 0, 1920, 1032)},
                {'rect': (1920, 0, 3840, 1080), 'work': (1920, 0, 3840, 1080)}]           # second: auto-hide taskbar
        self.assertEqual(fullscreen_on((0, 0, 1920, 1080), mons, False), [0])            # fullscreen video
        self.assertEqual(fullscreen_on((0, 0, 1920, 1032), mons, True), [])              # maximised, taskbar shown
        self.assertEqual(fullscreen_on((1920, 0, 3840, 1080), mons, True), [])           # maximised, auto-hide bar
        self.assertEqual(fullscreen_on((1920, 0, 3840, 1080), mons, False), [1])         # fullscreen game
        self.assertEqual(fullscreen_on((100, 100, 900, 700), mons, False), [])

    def test_video_player_controls_are_not_platforms(self):
        from desktop.uia_source import drop_player_controls
        player = ('box', 1803, 213, 2537, 626)                      # layout measured on a live YouTube page
        els = [('box', 1803, 207, 2536, 633),                       # the player's outer wrapper
               player,
               ('button', 1893, 560, 1953, 621),                    # mute button in the faded-out control bar
               ('image', 1821, 480, 2519, 541),                     # control-bar gradient
               ('button', 1200, 300, 1300, 340)]                    # a real button beside the video
        seek = [(1821, 539, 2519, 549)]
        kept = drop_player_controls(els, seek)
        self.assertEqual(kept, [els[0], player, els[4]])

    def test_a_pane_with_a_small_slider_is_not_a_player(self):
        from desktop.uia_source import drop_player_controls
        els = [('box', 0, 0, 1400, 900), ('button', 100, 100, 200, 140), ('box', 50, 600, 1300, 700)]
        volume = [(1000, 800, 1150, 810)]                           # a short slider: settings, volume, ...
        self.assertEqual(drop_player_controls(els, volume), els)
        top_slider = [(10, 50, 1390, 60)]                           # a full-width slider at the top: not a seek bar
        self.assertEqual(drop_player_controls(els, top_slider), els)


if __name__ == '__main__':
    unittest.main()
