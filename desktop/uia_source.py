"""Windows UI Automation source: the apps' and browser tabs' own element structure (positions + control types only).

Approach ported from the user's Desktop Dude project (desktop/feature_scanner.py, desktop/features.py):
  * Chromium / Electron windows keep the web page in a Chrome_RenderWidgetHostHWND child; asking it for its
    IAccessible (AccessibleObjectFromWindow, as screen readers do) makes it build the full page tree, so thumbnails,
    images and buttons are reported, not just the browser chrome.
  * Every element is read (TrueCondition, cached rectangle + control type + IsOffscreen, never names or text) and
    CLASSIFIED by type and size: buttons, input fields, images, boxes (card-sized groups / links / list items) and
    media players; text, tiny and window-sized elements are ignored.
  * Elements must lie inside their window; positions are kept relative to the window (moving windows carry them).
  * Scrolling: the page's scroll position (UIA ScrollPattern) of the foreground window and the window under the
    cursor is polled ~12x per second; when it changes, that window's elements shift at once and the window is
    rescanned once scrolling settles. Platform keys are page-relative, so the spider rides an element while it
    scrolls.
Runs on its own thread with its own COM apartment; a scan round has a 0.3 s budget.
"""
import ctypes
import threading
import time
from ctypes import wintypes

from desktop import colliders as C

user32 = ctypes.windll.user32
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetForegroundWindow.restype = wintypes.HWND
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

PAGE_CHILD_CLASSES = ('Chrome_RenderWidgetHostHWND',)
MAX_ELEMENTS = 160
SCAN_BUDGET_S = 0.3
FG_MAX_AGE_S, BG_MAX_AGE_S = 0.8, 3.0
POLL_S = 0.033                   # scroll position polled ~30x per second
SETTLE_S = 0.3

# UI Automation control type ids
BUTTON, CHECKBOX, IMAGE, HYPERLINK, LISTITEM, EDIT, CUSTOM, GROUP = (50000, 50002, 50006, 50005, 50007, 50004,
                                                                      50025, 50026)
DOCUMENT = 50030
SLIDER = 50015                   # seek bars: how video players are recognised


def classify(ct, l, t, r, b, win):
    """Element kind by control type and size (Desktop Dude's classify_element), or None."""
    w, h = r - l, b - t
    ww, wh = win[2] - win[0], win[3] - win[1]
    if w <= 0 or h <= 0 or (w >= ww * 0.97 and h >= wh * 0.6):
        return None
    if ct in (BUTTON, CHECKBOX):
        return 'button' if 22 <= w <= 420 and 14 <= h <= 140 else None
    if ct == EDIT:
        return 'field' if w >= 120 and 18 <= h <= 90 else None
    if ct in (IMAGE, GROUP, CUSTOM, HYPERLINK, LISTITEM):
        if w >= ww * 0.33 and 1.25 <= w / max(1, h) <= 2.4 and h >= 120:
            return 'media'
        if ct == IMAGE and w >= 40 and h >= 30:
            return 'image'
        if w >= 120 and h >= 60:
            return 'box'
    return None


def fully_covered(rect, above):
    """True when one window higher in the z-order hides `rect` completely (nothing of it can be stood on)."""
    return any(a[0] <= rect[0] and a[1] <= rect[1] and a[2] >= rect[2] and a[3] >= rect[3] for a in above)


def page_children(hwnd):
    out = []

    def cb(h, _):
        buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(h, buf, 64)
        if buf.value in PAGE_CHILD_CLASSES and user32.IsWindowVisible(h):
            out.append(int(h))
        return True
    user32.EnumChildWindows(hwnd, _ENUM(cb), 0)
    return out


def wake_accessibility(hwnd):
    """Ask a Chromium page for its IAccessible, as screen readers do, so it builds its accessibility tree."""
    try:
        import comtypes
        iid = comtypes.GUID('{618736E0-3C3D-11CF-810C-00AA00389B71}')         # IID_IAccessible
        p = ctypes.POINTER(comtypes.IUnknown)()
        ctypes.oledll.oleacc.AccessibleObjectFromWindow(hwnd, 0xFFFFFFFC, ctypes.byref(iid), ctypes.byref(p))
    except Exception:
        pass


class UIASource:
    def __init__(self):
        self.lock = threading.Lock()
        self.targets = []            # [(hwnd, rect, class)] frontmost first (main thread)
        self.results = {}            # hwnd -> {'rect', 'els': [(kind, l, t, r, b)], 'doc', 't', 'scroll'}
        self.error = None
        self.ok = False
        self.scan_ms = {}
        self._roots = {}             # hwnd -> (time, [page child hwnds])
        self._woken = set()
        self._scroll_el = {}         # hwnd -> (found at, element or None)
        self._scroll_pos = {}        # hwnd -> last offset
        self._dirty = {}             # hwnd -> time of the last scroll movement
        self.scroll = {}             # hwnd -> cumulative px scrolled (page-relative keys)

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def set_targets(self, targets):
        with self.lock:
            self.targets = list(targets)

    def snapshot(self):
        with self.lock:
            return {h: dict(r) for h, r in self.results.items()}

    # ------------------------------------------------------------------ worker thread
    def _init(self):
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass                                       # comtypes already initialised COM for this thread
        comtypes.client.GetModule('UIAutomationCore.dll')
        from comtypes.gen import UIAutomationClient as U
        self.U = U
        self.ua = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        self.cache = self.ua.CreateCacheRequest()
        for prop in (30001, 30003, 30022):             # BoundingRectangle, ControlType, IsOffscreen
            self.cache.AddProperty(prop)
        self.true = self.ua.CreateTrueCondition()
        # Filtered on the provider's side: only on-screen elements of the control types classify() can use (and the
        # document). Same result as walking every element, at a fraction of the cross-process cost.
        types = (BUTTON, CHECKBOX, IMAGE, HYPERLINK, LISTITEM, EDIT, CUSTOM, GROUP, DOCUMENT, SLIDER)
        cond = self.ua.CreatePropertyCondition(30003, types[0])
        for t in types[1:]:
            cond = self.ua.CreateOrCondition(cond, self.ua.CreatePropertyCondition(30003, t))
        self.scan_cond = self.ua.CreateAndCondition(self.ua.CreatePropertyCondition(30022, False), cond)
        self.doc_cond = self.ua.CreatePropertyCondition(30003, DOCUMENT)
        self.scroll_cond = self.ua.CreatePropertyCondition(30034, True)          # IsScrollPatternAvailable

    def _run(self):
        try:
            self._init()
            self.ok = True
        except Exception as e:                        # comtypes missing / UIA unavailable: windows only
            self.error = repr(e)
            return
        last_full = 0.0
        while True:
            time.sleep(POLL_S)
            try:
                self._poll_scroll()
            except Exception:
                pass
            now = time.monotonic()
            settled = [h for h, t in list(self._dirty.items()) if now - t > SETTLE_S]
            if settled or now - last_full > 0.25:
                for h in settled:
                    self._dirty.pop(h, None)
                    with self.lock:
                        if h in self.results:
                            self.results[h]['t'] = 0.0             # rescan the real layout after scrolling
                try:
                    self._scan_round()
                except Exception as e:
                    self.error = repr(e)
                last_full = now

    def _content_roots(self, hwnd):
        now = time.monotonic()
        got = self._roots.get(hwnd)
        if got is None or now - got[0] > 4.0:
            kids = page_children(hwnd)
            for k in kids:
                if k not in self._woken:
                    self._woken.add(k)
                    wake_accessibility(k)
            got = (now, kids)
            self._roots[hwnd] = got
        return [hwnd] + got[1]

    def _scan_round(self):
        with self.lock:
            targets = list(self.targets)
        fg = int(user32.GetForegroundWindow() or 0)
        now = time.monotonic()
        end = time.perf_counter() + SCAN_BUDGET_S
        hidden = {t[0] for z, t in enumerate(targets) if fully_covered(t[1], [u[1] for u in targets[:z]])}
        order = sorted([t for t in targets if t[0] not in hidden][:8], key=lambda t: t[0] != fg)   # foreground first
        for hwnd, rect, cls in order:
            if time.perf_counter() > end:
                break
            with self.lock:
                old = self.results.get(hwnd)
            max_age = FG_MAX_AGE_S if hwnd == fg else BG_MAX_AGE_S
            if old is not None and now - old['t'] < max_age and hwnd not in self._dirty and \
                    (old['rect'][2] - old['rect'][0], old['rect'][3] - old['rect'][1]) == \
                    (rect[2] - rect[0], rect[3] - rect[1]):
                continue                                   # fresh enough; moves are handled by re-offsetting
            t0 = time.perf_counter()
            els, doc = self._scan_window(hwnd, rect)
            self.scan_ms[hwnd] = (time.perf_counter() - t0) * 1000
            if old is not None and old['rect'] == rect:
                d = scroll_shift(old['els'], els)            # exact correction of the estimated scroll offset
                if d:
                    self.scroll[hwnd] = self.scroll.get(hwnd, 0.0) - d
            with self.lock:
                self.results[hwnd] = {'rect': rect, 'els': els, 'doc': doc, 't': now,
                                      'scroll': self.scroll.get(hwnd, 0.0)}
        live = {t[0] for t in targets}
        with self.lock:
            for h in [h for h in self.results if h not in live]:
                del self.results[h]

    def _scan_window(self, hwnd, rect):
        out, doc, sliders = [], None, []
        roots = self._content_roots(hwnd)
        for i_root, root in enumerate(roots):
            if i_root > 0 and doc is not None:
                break                       # the window's own tree already held the page: don't walk it twice
            try:
                el = self.ua.ElementFromHandle(ctypes.c_void_p(root))
                arr = el.FindAllBuildCache(4, self.scan_cond, self.cache)     # TreeScope_Descendants
            except Exception:
                continue
            for i in range(min(arr.Length, 2500)):
                try:
                    e = arr.GetElement(i)
                    if e.CachedIsOffscreen:
                        continue
                    b = e.CachedBoundingRectangle
                    ct = int(e.CachedControlType)
                except Exception:
                    continue
                if ct == DOCUMENT and doc is None and b.right - b.left > 50 and b.bottom - b.top > 50:
                    doc = (b.left, b.top, b.right, b.bottom)
                if ct == SLIDER:
                    if b.right - b.left > 40:
                        sliders.append((b.left, b.top, b.right, b.bottom))
                    continue
                kind = classify(ct, b.left, b.top, b.right, b.bottom, rect)
                if kind and b.left >= rect[0] - 2 and b.right <= rect[2] + 2 and b.top >= rect[1] and \
                        b.bottom <= rect[3] + 2:
                    out.append((kind, b.left, b.top, b.right, b.bottom))
        uniq = drop_player_controls(list(dict.fromkeys(out)), sliders)
        uniq.sort(key=lambda e: (e[0] != 'media', -(e[3] - e[1]) * (e[4] - e[2])))
        return uniq[:MAX_ELEMENTS], doc

    # ------------------------------------------------------------------ scrolling
    def _scroll_targets(self):
        out = []
        fg = user32.GetForegroundWindow()
        if fg:
            out.append(int(fg))
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            h = user32.WindowFromPoint(pt)
            h = int(user32.GetAncestor(h, 2) or 0) if h else 0
            if h and h not in out:
                out.append(h)
        with self.lock:
            return [h for h in out if h in self.results]

    def _find_scrollable(self, hwnd):
        for h in reversed(self._content_roots(hwnd)):
            try:
                root = self.ua.ElementFromHandle(ctypes.c_void_p(h))
                cands = [root, root.FindFirst(4, self.doc_cond), root.FindFirst(4, self.scroll_cond)]
            except Exception:
                continue
            for el in cands:
                if not el:
                    continue
                try:
                    pat = el.GetCurrentPattern(10004)
                    if pat and pat.QueryInterface(self.U.IUIAutomationScrollPattern).CurrentVerticallyScrollable:
                        return el
                except Exception:
                    continue
        return None

    def _poll_scroll(self):
        now = time.monotonic()
        for hwnd in self._scroll_targets():
            found = self._scroll_el.get(hwnd)
            if found is None or (found[1] is None and now - found[0] > 6.0) or now - found[0] > 15.0:
                el = self._find_scrollable(hwnd)
                self._scroll_pos.pop(hwnd, None)
                found = (now, el)
                self._scroll_el[hwnd] = found
            el = found[1]
            if el is None:
                continue
            try:
                sp = el.GetCurrentPattern(10004).QueryInterface(self.U.IUIAutomationScrollPattern)
                pct, view = sp.CurrentVerticalScrollPercent, sp.CurrentVerticalViewSize
                r = el.CurrentBoundingRectangle
            except Exception:
                self._scroll_el.pop(hwnd, None)
                continue
            vh = r.bottom - r.top
            if pct < 0 or view <= 0 or vh <= 0:
                continue
            offset = pct / 100.0 * (vh * 100.0 / view - vh)
            last = self._scroll_pos.get(hwnd)
            self._scroll_pos[hwnd] = offset
            if last is not None and abs(offset - last) >= 1.0:
                self._shift(hwnd, offset - last)

    def _shift(self, hwnd, dy):
        """Page content moved up by dy px: shift the window's elements now, rescan when scrolling settles."""
        self.scroll[hwnd] = self.scroll.get(hwnd, 0.0) + dy
        self._dirty[hwnd] = time.monotonic()
        d = round(dy)
        with self.lock:
            r = self.results.get(hwnd)
            if r is not None:
                r['els'] = [(k, l, t - d, rr, b - d) for k, l, t, rr, b in r['els']]
                r['scroll'] = self.scroll[hwnd]


def scroll_shift(old_els, new_els, tol=2):
    """Vertical shift (px) of a page between two scans: the most common offset of same-sized elements (Desktop Dude's
    scroll_shift). Positive: the content is lower than the old (scroll-shifted) positions predicted."""
    from collections import Counter
    votes, index = Counter(), {}
    for e in old_els:
        index.setdefault((e[0], round(e[1] / tol), round((e[3] - e[1]) / tol), round((e[4] - e[2]) / tol)), []).append(e)
    for e in new_els:
        for o in index.get((e[0], round(e[1] / tol), round((e[3] - e[1]) / tol), round((e[4] - e[2]) / tol)), ()):
            votes[e[2] - o[2]] += 1
    if not votes:
        return 0
    dy, n = votes.most_common(1)[0]
    return dy if n >= 3 and n >= len(new_els) * 0.25 else 0


def colliders_for_window(hwnd, res, cur_rect, covers, scale, min_len=30):
    """Platforms (top edges) and anchors (bottom edges) for one window's classified elements. Elements move with
    the window; keys are page-relative so the spider rides an element while the page scrolls."""
    dx, dy = cur_rect[0] - res['rect'][0], cur_rect[1] - res['rect'][1]
    L, T, R, B = cur_rect
    src = 'uia:%d' % hwnd
    out, seen = [], set()
    scroll = res.get('scroll', 0.0)
    for kind, l, t, r, b in res['els']:
        l, t, r, b = l + dx, t + dy, r + dx, b + dy
        if t < T or b > B + 2:                         # scrolled out of view
            continue
        if not (T + 30 < t < B - 20):                  # hugging the window's top / bottom edge
            continue
        x0, x1 = max(l, L) + 2, min(r, R) - 2
        page_y = round(t - T + scroll)
        for a, c in _uncovered(x0, x1, t, covers):
            if c - a < min_len:
                continue
            key = '%s.%d.%d.%d' % (kind, round((a - L) / 4), round(page_y / 4), round((c - a) / 4))
            if key in seen:
                continue
            seen.add(key)
            out.append(C.platform(key, src, a / scale, t / scale, c / scale, t / scale, meta={'kind': kind}))
            if T + 30 < b < B:
                out.append(C.Collider(key + '.b', src, 'anchor', (a / scale, b / scale, c / scale, b / scale),
                                      meta={'kind': kind}))
    return out


def video_players(els, sliders):
    """Rectangles of video players: the smallest element that holds a seek bar, i.e. a slider spanning at least 60 %
    of its width in its bottom 40 %. Recognised by layout only (no names, any language)."""
    out = []
    for s in sliders:
        sw = s[2] - s[0]
        best = None
        for e in els:
            l, t, r, b = e[1:]
            w, h = r - l, b - t
            if w <= 0 or h <= 0 or not (l - 2 <= s[0] and s[2] <= r + 2 and t <= s[1] and s[3] <= b + 2):
                continue
            if sw >= 0.6 * w and s[1] >= t + 0.6 * h and (best is None or w * h < best[0]):
                best = (w * h, (l, t, r, b))
        if best and best[1] not in out:
            out.append(best[1])
    return out


def drop_player_controls(els, sliders):
    """A video player's buttons, bars and overlays stay "on screen" for UI Automation even while faded out, so they
    would be invisible platforms: keep the player's own outline, drop what lies inside it."""
    players = video_players(els, sliders)
    if not players:
        return els
    return [e for e in els if not inside_any(e[1:], players)]


def inside_any(rect, outers, tol=2):
    """True when `rect` lies within one of `outers` (a few px of slack), and is not that same rectangle."""
    l, t, r, b = rect
    return any(o[0] - tol <= l and o[1] - tol <= t and r <= o[2] + tol and b <= o[3] + tol and tuple(o) != tuple(rect)
               for o in outers)


def _uncovered(x1, x2, y, covers):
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
