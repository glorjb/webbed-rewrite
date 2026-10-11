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
