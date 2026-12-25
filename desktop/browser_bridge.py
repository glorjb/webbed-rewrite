"""Browser DOM source for the collider world (first inner-window detector).

Data path: extension content script -> service worker -> native host (browser/host) -> TCP 127.0.0.1:47811 -> here.
Messages carry only element rectangles (CSS px, viewport-relative), a coarse kind code, the viewport size, the
devicePixelRatio and the window position. This module:
  1. matches each tab's viewport to a Chromium page area on screen (Chrome_RenderWidgetHostHWND child window, physical
     px) by its physical size (innerWidth/innerHeight * devicePixelRatio) and position;
  2. maps rectangles: physical = viewport_origin + css * devicePixelRatio (devicePixelRatio already includes the
     browser zoom and the monitor's Windows scaling), then game px = physical / scale;
  3. turns each element into a one-way PLATFORM on its top edge (stand, walk, land, anchor) and an anchor-only
     segment on its bottom edge, clipped where windows above the browser cover it.
Interface for further detectors (UI Automation, image segmentation): produce desktop.colliders.Collider lists per
source and call World.set_source(source, colliders).
"""
import json
import socket
import threading
import time

from desktop import colliders as C
from desktop import winenv as WE

PORT = 47811
STALE_S = 3.0
SIZE_TOL = 6          # physical px tolerance when matching a viewport size


class BridgeServer:
    """Accepts local connections from the native host; keeps the latest message per tab (thread-safe)."""
    def __init__(self, port=PORT):
        self.port = port
        self.lock = threading.Lock()
        self.tabs = {}                 # tab id -> (receive time, message)
        self.msgs = 0
        self.error = None
        self.sock = None

    def start(self):
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.bind(('127.0.0.1', self.port))           # loopback only
            self.sock.listen(4)
        except OSError as e:
            self.error = str(e)
            return False
        threading.Thread(target=self._accept, daemon=True).start()
        return True

    def _accept(self):
        while True:
            try:
                conn, addr = self.sock.accept()
            except OSError:
                return
            if addr[0] != '127.0.0.1':
                conn.close()
                continue
            threading.Thread(target=self._read, args=(conn,), daemon=True).start()

    def _read(self, conn):
        buf = b''
        with conn:
            while True:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                buf += chunk
                while b'\n' in buf:
                    line, buf = buf.split(b'\n', 1)
                    try:
                        self.feed(json.loads(line))
                    except ValueError:
                        pass

    def feed(self, msg):
        if not isinstance(msg, dict) or 'tab' not in msg:
            return
        with self.lock:
            self.msgs += 1
            if msg.get('type') == 'gone':
                self.tabs.pop(msg['tab'], None)
            elif msg.get('type') == 'geom':
                self.tabs[msg['tab']] = (time.monotonic(), msg)

    def snapshot(self):
        now = time.monotonic()
        with self.lock:
            for t in [t for t, (ts, _) in self.tabs.items() if now - ts > STALE_S]:
                del self.tabs[t]
            return {t: m for t, (ts, m) in self.tabs.items()}


def match_viewport(msg, viewports, tops, clients=None):
    """The on-screen page area that shows this tab, or None (tab hidden, browser minimised or covered).
    `viewports`: page areas found as Chrome_RenderWidgetHostHWND children or UI Automation documents.
    `clients`: {z: client rect} of Chromium windows without such a child (Opera GX): the page area is then taken as
    the bottom-right part of the client area with the page's own size (browser UI above, sidebars on the left)."""
    if not msg.get('visible'):
        return None
    dpr = float(msg.get('dpr') or 1.0)
    w, h = msg['vw'] * dpr, msg['vh'] * dpr
    cands = [v for v in viewports
             if abs((v['rect'][2] - v['rect'][0]) - w) <= SIZE_TOL and abs((v['rect'][3] - v['rect'][1]) - h) <= SIZE_TOL]
    if not cands and clients:
        for z, c in clients.items():
            if c[2] - c[0] >= w - SIZE_TOL and c[3] - c[1] >= h - SIZE_TOL:
                cands.append({'top': tops[z]['hwnd'], 'z': z, 'rect': (round(c[2] - w), round(c[3] - h), c[2], c[3]),
                              'guessed': True})
    if len(cands) <= 1:
        return cands[0] if cands else None
    # several equal-sized windows: closest to the window position the page reports (screenX/Y in DIP)
    sx, sy = msg.get('sx', 0) * dpr, msg.get('sy', 0) * dpr
    return min(cands, key=lambda v: abs(tops[v['z']]['rect'][0] - sx) + abs(tops[v['z']]['rect'][1] - sy))


def _uncovered(x1, x2, y, covers):
    """x-intervals of the horizontal segment (x1..x2 at y) not covered by any rect in `covers`."""
    segs = [(x1, x2)]
    for c in covers:
        if not (c[1] <= y <= c[3]):
            continue
        nxt = []
        for a, b in segs:
            if c[2] <= a or c[0] >= b:
                nxt.append((a, b))
                continue
            if c[0] > a:
                nxt.append((a, c[0]))
            if c[2] < b:
                nxt.append((c[2], b))
        segs = nxt
    return [(a, b) for a, b in segs if b - a >= 4]


def colliders_for(tab, msg, vp, covers, scale, min_len_game=8):
    """Colliders (game px) for one tab shown in viewport `vp`; `covers` = physical rects of windows above it."""
    dpr = float(msg.get('dpr') or 1.0)
    ox, oy = vp['rect'][0], vp['rect'][1]
    L, T, Rr, B = vp['rect']
    src = 'browser:%s' % tab
    out = []
    for el in msg.get('els', []):
        try:
            eid, kind, x, y, w, h = el
        except (TypeError, ValueError):
            continue
        px1, py, px2 = ox + x * dpr, oy + y * dpr, ox + (x + w) * dpr
        pyb = oy + (y + h) * dpr
        px1, px2 = max(px1, L), min(px2, Rr)                     # clip to the visible page area
        if px2 - px1 < 2 or not (T <= py <= B):
            continue
        for k, (a, b) in enumerate(_uncovered(px1, px2, py, covers)):
            if (b - a) / scale < min_len_game:
                continue
            out.append(C.platform('%s.%d' % (eid, k), src, a / scale, py / scale, b / scale, py / scale,
                                  meta={'kind': kind}))
        if T <= pyb <= B:
            for k, (a, b) in enumerate(_uncovered(px1, px2, pyb, covers)):
                out.append(C.Collider('%s.b%d' % (eid, k), src, 'anchor', (a / scale, pyb / scale, b / scale,
                                                                          pyb / scale), meta={'kind': kind}))
    return out


class BrowserSource:
    """Glue between the server, the window list and the World."""
    def __init__(self, world, scale, server=None):
        self.world, self.scale = world, scale
        self.server = server or BridgeServer()
        self.active = set()
        self.status = {}
        self.matched_tops = set()      # top-level hwnds whose page content is a collider source
        self.top_of = {}               # source -> top-level hwnd that shows it

    def update(self, tops, viewports, docs=None):
        """docs: {top hwnd: web document rect} from UI Automation (exact page areas for any Chromium browser)."""
        tabs = self.server.snapshot()
        live, tops_used = set(), set()
        clients = None
        if tabs:
            have = {v['top'] for v in viewports}
            vps = list(viewports)
            for z, t in enumerate(tops):
                d = (docs or {}).get(t['hwnd'])
                if d and t['class'] == 'Chrome_WidgetWin_1':
                    vps.append({'top': t['hwnd'], 'z': z, 'rect': d, 'uia': True})
                    have.add(t['hwnd'])
            clients = {}
            for z, t in enumerate(tops):
                if t['class'] == 'Chrome_WidgetWin_1' and t['hwnd'] not in have:
                    c = WE.client_rect(t['hwnd'])
                    if c:
                        clients[z] = c
            viewports = vps
        for tab, msg in tabs.items():
            vp = match_viewport(msg, viewports, tops, clients)
            src = 'browser:%s' % tab
            if vp is None:
                continue
            covers = [t['rect'] for t in tops[:vp['z']] if not t['tool']]
            cols = colliders_for(tab, msg, vp, covers, self.scale)
            self.world.set_source(src, cols)
            dpr = float(msg.get('dpr') or 1.0)                  # page coordinates for scroll-proof web ends
            self.world.frames[src] = (vp['rect'][0] / self.scale, vp['rect'][1] / self.scale,
                                      float(msg.get('scx', 0)) * dpr / self.scale,
                                      float(msg.get('scy', 0)) * dpr / self.scale)
            live.add(src)
            tops_used.add(vp['top'])
            self.top_of[src] = vp['top']
            self.status[tab] = {'viewport': vp['rect'], 'elements': len(msg.get('els', [])), 'colliders': len(cols),
                                'dpr': msg.get('dpr'),
                                'placed_by': 'guess' if vp.get('guessed') else 'uia' if vp.get('uia') else 'hwnd'}
        for src in self.active - live:
            self.world.clear_source(src)
            self.top_of.pop(src, None)
        self.active = live
        changed = tops_used != self.matched_tops
        self.matched_tops = tops_used
        return changed
