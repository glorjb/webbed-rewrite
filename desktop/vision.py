"""Visual check of reported surfaces: keep a DOM / UI Automation edge only where the screen actually shows an edge.

Reported element rectangles are not what the user sees: a list item or a paragraph has no visible top edge (same
background above and below), while an image, a button, a card or a tab has one. A background thread captures the
screen under the overlay (desktop.screencap, overlays excluded) about twice a second and, for every candidate edge,
compares the pixel rows just above and just below it, column by column. The edge is kept, trimmed to its longest
visibly contrasting run, or rejected. Verdicts are cached per collider key, so a page element keeps its verdict
while it scrolls. Pixels are only compared in memory; nothing is stored.
"""
import threading
import time

import numpy as np

from desktop import colliders as C

CHECK_EVERY_S = 0.5
CONTRAST = 22          # 0..255 per channel: minimum difference between the rows above and below the edge
MIN_RUN_PX = 16        # physical px
MIN_RUN_FRAC = 0.35    # of the candidate's length
GAP_PX = 6             # contrast gaps this small do not break a run (antialiasing, text touching the edge)
MIN_DENSITY = 0.75     # share of contrasting columns inside the run: real edges are continuous
RECHECK_S = 3.0        # verdicts are refreshed (contents can change: images loading, hover states)
SNAP_PX = 6            # search this far above / below the reported edge for the drawn one
CONFIRM = 2            # an edge must be seen in this many consecutive checks at the same height (videos flicker)


def _runs(ok, gap):
    """Longest run of True in `ok` allowing gaps of up to `gap` False values: (start, end) or None."""
    idx = np.flatnonzero(ok)
    if idx.size == 0:
        return None
    best, s, prev = None, idx[0], idx[0]
    for i in idx[1:]:
        if i - prev > gap + 1:
            if best is None or prev - s > best[1] - best[0]:
                best = (s, prev)
            s = i
        prev = i
    if best is None or prev - s > best[1] - best[0]:
        best = (s, prev)
    return int(best[0]), int(best[1]) + 1


def _edge_at(seg, y, x1, x2):
    """Contrasting columns for an edge at row y of seg (int16, rows x cols x 3)."""
    above = seg[y - 4:y - 1].mean(axis=0)
    below = seg[y + 1:y + 4].mean(axis=0)
    line = seg[y - 1:y + 1].mean(axis=0)
    c1 = np.abs(above - below).max(axis=1)
    c2 = np.minimum(np.abs(line - above).max(axis=1), np.abs(line - below).max(axis=1))
    ok = (c1 >= CONTRAST) | (c2 >= CONTRAST)
    run = _runs(ok, GAP_PX)
    if run is None:
        return None
    a, b = run
    if b - a < max(MIN_RUN_PX, MIN_RUN_FRAC * (x2 - x1)):
        return None
    if ok[a:b].mean() < MIN_DENSITY:          # glyph tops of a text line contrast in scattered columns only
        return None
    step = np.abs(seg[y] - seg[y - 1]).max(axis=1)[a:b].mean()   # single-row step: pins the exact row
    return a, b, float(np.maximum(c1, c2)[a:b].mean()), float(step)


def edge_span(img, x1, x2, y, slack=None):
    """Visible edge near row y of img (BGRA, offset to the candidate's region): (a, b, dy) = contrasting columns
    [a, b) relative to x1 and the row offset dy of the real edge (reported rectangles are often a few px off the
    drawn edge: padding, rounded corners), or None. Two tests per column: background differs above/below (image,
    filled button) or the row itself is a line (bordered card on the same background). Chooses the strongest edge
    (contrast across the edge, then the sharpest single-row step), then the longest run, then the smallest |dy|."""
    slack = SNAP_PX if slack is None else slack
    h = img.shape[0]
    if x2 - x1 < MIN_RUN_PX:
        return None
    seg = img[:, x1:x2, :3].astype(np.int16)
    best = None
    for dy in sorted(range(-slack, slack + 1), key=abs):
        yy = y + dy
        if yy < 4 or yy > h - 5:
            continue
        run = _edge_at(seg, yy, x1, x2)
        if run is None:
            continue
        score = (round(run[2]), round(run[3]), run[1] - run[0])
        if best is None or score > best[0]:
            best = (score, (run[0], run[1], dy))
    return best[1] if best else None


class VisualCheck:
    """Background verifier. Main thread: set_candidates([(key, x1, x2, y)] physical px) and read verdicts."""
    def __init__(self, grab):
        self.grab = grab                 # grab(l, t, r, b) -> BGRA ndarray or None
        self.lock = threading.Lock()
        self.cands = []
        self.verdicts = {}               # key -> (ok, a_frac, b_frac, time, dy_px, consecutive hits)
        self.last_ms = 0.0
        self.error = None

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def set_candidates(self, cands):
        with self.lock:
            self.cands = list(cands)

    def verdict(self, key):
        return self.verdicts.get(key)

    def _run(self):
        while True:
            t0 = time.perf_counter()
            try:
                self._check_once()
            except Exception as e:           # keep the app running; report in the debug status
                self.error = repr(e)
            self.last_ms = (time.perf_counter() - t0) * 1000
            time.sleep(CHECK_EVERY_S)

    def _check_once(self):
        with self.lock:
            cands = list(self.cands)
        now = time.monotonic()
        V = self.verdicts
        todo = [c for c in cands if c[0] not in V or V[c[0]][5] < CONFIRM and V[c[0]][5] > 0
                or now - V[c[0]][3] > RECHECK_S]
        if not todo:
            return
        l = int(min(c[1] for c in todo)) - 2
        r = int(max(c[2] for c in todo)) + 2
        t = int(min(c[3] for c in todo)) - 6 - SNAP_PX
        b = int(max(c[3] for c in todo)) + 6 + SNAP_PX
        img = self.grab(l, t, r, b)
        if img is None:
            return
        out = {}
        for key, x1, x2, y in todo:
            xa, xb, yy = int(round(x1)) - l, int(round(x2)) - l, int(round(y)) - t
            span = edge_span(img, max(0, xa), min(img.shape[1], xb), yy)
            n = max(1, xb - xa)
            prev = V.get(key)
            if span is None:
                out[key] = (False, 0.0, 0.0, now, 0, 0)
                continue
            a, b2, dy = span
            a += max(0, xa) - xa
            b2 += max(0, xa) - xa
            same = prev is not None and prev[5] > 0 and abs(prev[4] - dy) <= 1
            hits = min(CONFIRM, prev[5] + 1) if same else 1
            out[key] = (hits >= CONFIRM, a / n, b2 / n, now, dy, hits)
        self.verdicts.update(out)
        if len(self.verdicts) > 20000:          # forget old keys
            live = {c[0] for c in cands}
            self.verdicts = {k: v for k, v in self.verdicts.items() if k in live}


def filter_colliders(cols, check, scale):
    """Apply verdicts to a source's colliders: platforms and anchor edges are kept (trimmed) only when verified
    visible; unverified ones are left out until checked. Returns (kept, candidates for the checker)."""
    kept, cands = [], []
    for c in cols:
        if c.kind not in ('platform', 'anchor'):
            kept.append(c)
            continue
        g = c.geom
        cands.append((c.key, g[0] * scale, g[2] * scale, g[1] * scale))
        v = check.verdict(c.key)
        if not v or not v[0]:
            continue
        x1 = g[0] + (g[2] - g[0]) * v[1]
        x2 = g[0] + (g[2] - g[0]) * v[2]
        y1 = g[1] + (g[3] - g[1]) * v[1] + v[4] / scale          # snapped to the drawn edge
        y2 = g[1] + (g[3] - g[1]) * v[2] + v[4] / scale
        kept.append(C.Collider(c.cid, c.source, c.kind, (x1, y1, x2, y2), c.anchorable, c.meta))
    return kept, cands


# ---------------------------------------------------------------------------------------------------------------
# Screen-wide visual edges: surfaces that no detector reports (game windows, pictures, video frames, panels).
# Only long, continuous, stable horizontal edges: words and glyph tops are short, moving video content changes
# between captures. Analysed at half resolution (2 physical px precision).

EDGE_EVERY_S = 1.0
EDGE_CONTRAST = 28
EDGE_MIN_LEN_PX = 120          # physical px
EDGE_DENSITY = 0.85
EDGE_MAX = 200
EDGE_MAX_CV = 0.45             # contrast variation along a real edge (measured: real 0.00-0.27, text up to 0.55)


def screen_edges(img, contrast=EDGE_CONTRAST, min_len=EDGE_MIN_LEN_PX, density=EDGE_DENSITY, step=2,
                 max_cv=None):
    """[(y, x1, x2, strength)] long horizontal edges in img (BGRA), coordinates in img pixels."""
    g = img[::step, ::step, :3].max(axis=2).astype(np.int16)
    if g.shape[0] < 8:
        return []
    up = (g[:-6] + g[1:-5] + g[2:-4]) // 3
    dn = (g[4:-2] + g[5:-1] + g[6:]) // 3
    diff = np.abs(up - dn)
    mask = diff >= contrast
    ml = max(2, min_len // step)
    segs = []
    for row in np.flatnonzero(mask.sum(axis=1) >= ml):
        m = mask[row]
        d = np.diff(np.concatenate(([0], m.view(np.int8), [0])))
        runs = []
        for s, e in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
            if runs and s - runs[-1][1] <= 2:
                runs[-1][1] = e
            else:
                runs.append([s, e])
        for s, e in runs:
            if e - s >= ml and m[s:e].mean() >= density:
                c = diff[row, s:e]
                if c.std() > (EDGE_MAX_CV if max_cv is None else max_cv) * c.mean():   # text: glyphs and gaps
                    continue
                segs.append((int((row + 3.5) * step), int(s * step), int(e * step), float(c.mean())))
    segs.sort(key=lambda t: -t[3])
    kept = []
    for y, s, e, st in segs:                      # strongest of near-duplicate rows
        if any(abs(y - y2) <= 4 * step and min(e, e2) - max(s, s2) > 0.5 * min(e - s, e2 - s2)
               for y2, s2, e2, _ in kept):
            continue
        kept.append((y, s, e, st))
        if len(kept) >= EDGE_MAX:
            break
    return kept


def stable(new, old, tol=4):
    """Edges of `new` also present in `old` (same row within tol px, >= 80 % overlap)."""
    out = []
    for y, s, e, st in new:
        for y2, s2, e2, _ in old:
            if abs(y - y2) <= tol and min(e, e2) - max(s, s2) >= 0.8 * (e - s):
                out.append((y, s, e, st))
                break
    return out


class ScreenCache:
    """One capture of every monitor, refreshed in the background and shared by both visual checks (a BitBlt of a
    whole monitor is the expensive part). grab(l, t, r, b) crops the latest frames."""
    def __init__(self, grab, monitors, every_s=1.0):
        self.raw, self.monitors, self.every = grab, monitors, every_s
        self.lock = threading.Lock()
        self.frames = {}                # device -> (time, rect, BGRA array)

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            for mo in self.monitors:
                img = self.raw(*mo['rect'])
                if img is not None:
                    with self.lock:
                        self.frames[mo['device']] = (time.monotonic(), mo['rect'], img)
            time.sleep(self.every)

    def frame(self, device):
        with self.lock:
            return self.frames.get(device)

    def grab(self, l, t, r, b):
        """Crop of the latest frames covering (l, t, r, b); parts outside every monitor are black."""
        with self.lock:
            frames = list(self.frames.values())
        if not frames:
            return None
        out = np.zeros((b - t, r - l, 4), np.uint8)
        for _, (ml, mt, mr, mb), img in frames:
            l2, t2, r2, b2 = max(l, ml), max(t, mt), min(r, mr), min(b, mb)
            if r2 > l2 and b2 > t2:
                out[t2 - t:b2 - t, l2 - l:r2 - l] = img[t2 - mt:b2 - mt, l2 - ml:r2 - ml]
        return out


class ScreenEdges:
    """Background detector: per monitor, edges seen in two consecutive shared captures."""
    def __init__(self, cache, monitors):
        self.cache, self.monitors = cache, monitors
        self.seen_frame = {}
        self.lock = threading.Lock()
        self.edges = []                 # [(y, x1, x2)] physical px, stable
        self.prev = {}
        self.last_ms = 0.0
        self.error = None

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def snapshot(self):
        with self.lock:
            return list(self.edges)

    def _run(self):
        while True:
            t0 = time.perf_counter()
            try:
                found = []
                for mo in self.monitors:
                    f = self.cache.frame(mo['device'])
                    if f is None:
                        continue
                    stamp, (l, t, r, b), img = f
                    if self.seen_frame.get(mo['device']) == stamp:      # no new capture yet: keep its edges
                        found += [x for x in self.snapshot() if l <= x[1] < r and t <= x[0] < b]
                        continue
                    self.seen_frame[mo['device']] = stamp
                    cur = screen_edges(img)
                    st = stable(cur, self.prev.get(mo['device'], []))
                    self.prev[mo['device']] = cur
                    found += [(y + t, s + l, e + l) for y, s, e, _ in st]
                with self.lock:
                    self.edges = found
            except Exception as e:
                self.error = repr(e)
            self.last_ms = (time.perf_counter() - t0) * 1000
            time.sleep(EDGE_EVERY_S)


def edge_colliders(edges, scale, covers_for=None):
    """Platforms (and anchors) for stable screen edges; keys are their rounded position."""
    out = []
    for y, s, e in edges:
        key = '%d.%d.%d' % (y // 4, s // 8, e // 8)
        out.append(C.platform(key, 'vision', s / scale, y / scale, e / scale, y / scale))
    return out


# ---------------------------------------------------------------------------------------------------------------
# Visual rectangles: thumbnails, images, GIFs, cards, buttons, video players. An object is something whose outline is
# visible: two matching vertical sides plus a top or bottom edge between them. Text never forms such outlines, so this
# is what turns into surfaces (top edge) and web anchors (all edges).

RECT_MIN_W, RECT_MIN_H = 60, 40       # physical px
RECT_TOL = 8


def find_rects(img, min_w=RECT_MIN_W, min_h=RECT_MIN_H, tol=RECT_TOL):
    """[(l, t, r, b)] visible rectangles in img (BGRA), img coordinates."""
    hs = screen_edges(img, min_len=min_w)
    vs = screen_edges(np.ascontiguousarray(img.transpose(1, 0, 2)), min_len=min_h, density=0.7, max_cv=10.0)
    vs.sort(key=lambda q: q[0])
    out = []
    for i, (x1, s1, e1, _) in enumerate(vs):
        for x2, s2, e2, _ in vs[i + 1:]:
            if x2 - x1 < min_w:
                continue
            t, b = max(s1, s2), min(e1, e2)
            if b - t < min_h or abs(s1 - s2) > 3 * tol and abs(e1 - e2) > 3 * tol:
                continue
            # a horizontal edge joining the two sides at the top or the bottom
            top = bot = None
            for y, a, c, _ in hs:
                if a - tol <= x1 + tol and c + tol >= x2 - tol and min(c, x2) - max(a, x1) >= 0.7 * (x2 - x1):
                    if abs(y - t) <= 2 * tol:
                        top = y if top is None or abs(y - t) < abs(top - t) else top
                    if abs(y - b) <= 2 * tol:
                        bot = y if bot is None or abs(y - b) < abs(bot - b) else bot
            if top is None and bot is None:
                continue
            out.append((x1, top if top is not None else t, x2, bot if bot is not None else b))
    # one rectangle per object: drop ones that share a side with a smaller one already kept
    out.sort(key=lambda q: (q[2] - q[0]) * (q[3] - q[1]))
    keep = []
    for q in out:
        if any(abs(q[1] - k[1]) <= tol and (abs(q[0] - k[0]) <= tol or abs(q[2] - k[2]) <= tol) for k in keep):
            continue
        keep.append(q)
    return keep


def stable_rects(new, old, tol=6):
    return [q for q in new if any(all(abs(q[i] - o[i]) <= tol for i in range(4)) for o in old)]


def rect_colliders(rects, scale):
    """Top edge = surface; all four edges = web anchors. Keys are the rounded position (stable while still)."""
    out = []
    for l, t, r, b in rects:
        key = '%d.%d.%d.%d' % (l // 6, t // 6, r // 6, b // 6)
        out.append(C.platform(key, 'vision', l / scale, t / scale, r / scale, t / scale, meta={'rect': True}))
        out.append(C.Collider(key + '.b', 'vision', 'anchor', (l / scale, b / scale, r / scale, b / scale)))
        out.append(C.Collider(key + '.l', 'vision', 'anchor', (l / scale, t / scale, l / scale, b / scale)))
        out.append(C.Collider(key + '.r', 'vision', 'anchor', (r / scale, t / scale, r / scale, b / scale)))
    return out


MOVING_FRAC = 0.03     # share of changed pixels inside a rectangle that marks it as video / animation
MOVING_DIFF = 24       # per-pixel brightness change counted as "changed"


class RectDetector:
    """Background: visual rectangles per monitor from the shared capture. A rectangle must be found in two consecutive
    captures; rectangles inside a region whose pixels change between captures (a playing video, an animated GIF) are
    dropped, the player's own frame is kept. Moving video content never becomes a surface."""
    def __init__(self, cache, monitors):
        self.cache, self.monitors = cache, monitors
        self.lock = threading.Lock()
        self.rects = []                 # [(l, t, r, b)] physical px
        self.prev = {}                  # device -> (stamp, rects, small grey frame)
        self.last_ms = 0.0
        self.error = None

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def snapshot(self):
        with self.lock:
            return list(self.rects)

    def _run(self):
        while True:
            t0 = time.perf_counter()
            try:
                self._once()
            except Exception as e:
                self.error = repr(e)
            self.last_ms = (time.perf_counter() - t0) * 1000
            time.sleep(EDGE_EVERY_S)

    def _once(self):
        found, changed = [], False
        for mo in self.monitors:
            f = self.cache.frame(mo['device'])
            if f is None:
                continue
            stamp, (l, t, r, b), img = f
            p = self.prev.get(mo['device'])
            if p is not None and p[0] == stamp:
                found += [q for q in self.rects if l <= q[0] < r and t <= q[1] < b]
                continue
            changed = True
            grey = img[::4, ::4, :3].max(axis=2).astype(np.int16)
            cur = find_rects(img)
            keep = cur
            if p is not None:
                keep = stable_rects(cur, p[1])
                moving = np.abs(grey - p[2]) >= MOVING_DIFF if p[2].shape == grey.shape else None
                if moving is not None:
                    def frac(q):
                        m = moving[q[1] // 4:q[3] // 4, q[0] // 4:q[2] // 4]
                        return float(m.mean()) if m.size else 0.0
                    players = [q for q in keep if frac(q) > MOVING_FRAC]
                    keep = [q for q in keep
                            if not any(o is not q and o[0] - 4 <= q[0] and o[1] - 4 <= q[1] and q[2] <= o[2] + 4
                                       and q[3] <= o[3] + 4 for o in players)]
            self.prev[mo['device']] = (stamp, cur, grey)
            found += [(q[0] + l, q[1] + t, q[2] + l, q[3] + t) for q in keep]
        if changed:
            with self.lock:
                self.rects = found
