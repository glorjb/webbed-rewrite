"""New web-layer instances are found where the game inserts them: at the END of the web layer's run in the active
list, not at the list tail (live 2026-10-11, room_Hub: new oWeb / oWebNode / oWebshotNode ids sit at the end of the
"Webs" run, followed by another layer's instances). Fake instance list; no game needed."""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools', 'reference'))
try:
    import webbed_probe as P   # noqa: E402  (Windows only: ctypes.WinDLL at import)
except (ImportError, AttributeError, OSError) as e:      # pragma: no cover
    P = None
    WHY = str(e)

ROOM = 0x1000


class FakeMem:
    def __init__(self, game):
        self.g = game

    def u32(self, a):
        if a == ROOM + P.ROOM_LAST_ACTIVE:
            return self.g.order[-1] if self.g.order else 0
        return None

    def raw(self, a, n):
        if a == ROOM + P.ROOM_LAST_ACTIVE and n == 8:
            return struct.pack('<Ii', self.g.order[-1] if self.g.order else 0, len(self.g.order))
        return None


class FakeGame:
    """Doubly linked active list in layer order; `insert` puts a new instance at the end of its layer's run."""
    def __init__(self, layout):
        self.inst, self.order, self.next_ptr, self.next_id = {}, [], 0x100, 100000
        self.m = FakeMem(self)
        for obj, layer in layout:
            self._make(obj, layer, len(self.order))

    def _make(self, obj, layer, pos):
        ptr, self.next_ptr = self.next_ptr, self.next_ptr + 0x200
        self.inst[ptr] = {'obj': obj, 'id': self.next_id, 'layer': layer}
        self.next_id += 1
        self.order.insert(pos, ptr)
        return ptr

    def insert(self, obj, layer):
        pos = max([i for i, p in enumerate(self.order) if self.inst[p]['layer'] == layer], default=-1) + 1
        return self._make(obj, layer, pos)

    def destroy(self, ptr):
        self.order.remove(ptr)
        del self.inst[ptr]

    def room_ptr(self):
        return ROOM

    def core(self, ptr):
        if ptr not in self.inst:
            return None
        i = self.order.index(ptr)
        d = self.inst[ptr]
        return {'phys': 0, 'flags': 0, 'id': d['id'], 'obj': d['obj'], 'image_angle': 0.0, 'x': 0.0, 'y': 0.0,
                'next': self.order[i + 1] if i + 1 < len(self.order) else 0,
                'prev': self.order[i - 1] if i > 0 else 0}

    def walk(self):
        for p in list(self.order):
            yield p, self.core(p)


@unittest.skipIf(P is None, 'webbed_probe not importable here')
class WebRunTracking(unittest.TestCase):
    def setUp(self):
        O = P.OBJ
        self.WEB, self.NODE, self.SHOT = O['oWeb'], O['oWebNode'], O['oWebshotNode']
        other = O['oPlayer']
        self.g = FakeGame([(other, 'Instances')] * 3 + [(self.NODE, 'Webs'), (self.WEB, 'Webs')]
                          + [(other, 'NPCs')] * 2 + [(other, 'Background')])
        self.rec = P.Recorder(self.g)
        self.rec.rediscover()

    def poll(self, frame):
        self.rec.new_events = []
        self.rec.poll_new_instances(frame)
        self.rec.poll_web_run(frame)
        return self.rec.new_events

    def test_insert_mid_list_is_detected_where_tail_tracking_saw_nothing(self):
        self.assertEqual(self.poll(1), [])
        shot = self.g.insert(self.SHOT, 'Webs')
        self.assertNotEqual(shot, self.g.order[-1])                  # not at the list tail
        ev = self.poll(2)
        self.assertEqual([(e['id'], e['obj'], e['via']) for e in ev],
                         [(self.g.inst[shot]['id'], self.SHOT, 'web_run')])
        self.assertIn(shot, self.rec.recent)                          # tracked every frame from now on
        self.assertEqual(self.poll(3), [])                            # reported once

    def test_several_inserts_in_one_frame_in_creation_order(self):
        a = self.g.insert(self.NODE, 'Webs')
        b = self.g.insert(self.WEB, 'Webs')
        ev = self.poll(2)
        self.assertEqual([e['id'] for e in ev], [self.g.inst[a]['id'], self.g.inst[b]['id']])

    def test_new_web_after_the_last_web_was_destroyed(self):
        last = [p for p in self.g.order if self.g.inst[p]['layer'] == 'Webs'][-1]
        self.g.destroy(last)
        self.assertEqual([e for e in self.poll(2) if 'id' in e], [])  # a deletion is not a new instance
        w = self.g.insert(self.WEB, 'Webs')
        self.assertEqual([e['id'] for e in self.poll(3) if 'id' in e], [self.g.inst[w]['id']])

    def test_web_run_ending_the_list(self):
        g = FakeGame([(P.OBJ['oPlayer'], 'Instances'), (self.WEB, 'Webs')])
        rec = P.Recorder(g)
        rec.rediscover()
        w = g.insert(self.WEB, 'Webs')
        rec.new_events = []
        rec.poll_web_run(5)
        self.assertEqual([e['id'] for e in rec.new_events], [g.inst[w]['id']])

    def test_new_webs_count_reaches_the_runner_state(self):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools', 'reference'))
        from autoref import state as S
        self.g.insert(self.WEB, 'Webs')
        self.g.insert(self.NODE, 'Webs')
        self.assertEqual(S.new_webs({'new_instances': self.poll(2)}), 1)


if __name__ == '__main__':
    unittest.main()
