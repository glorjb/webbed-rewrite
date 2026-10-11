"""Windows UI Automation source for the collider world (second inner-window detector).

A background thread asks UI Automation (read-only) for the interactive elements of the frontmost application windows
(buttons, tabs, list items, links, images, menu items, ...): control type + bounding rectangle only, no names, values
or text. Rectangles are stored relative to their window, so a moved window carries its elements immediately; the
scan itself repeats about once a second. The main thread turns them into one-way platforms (top edges) and
anchor-only bottom edges, clipped where windows above cover them (same rules as the browser DOM source).
Also reports each Chromium window's web-document rectangle, which the browser bridge uses to place pages in browsers
that have no Chrome_RenderWidgetHostHWND child window (Opera GX).
"""
import threading
import time

from desktop import colliders as C

SCAN_EVERY_S = 1.0
MAX_WINDOWS = 5
MAX_ELEMENTS = 300
MIN_W, MIN_H = 20, 12            # physical px
MAX_AREA_FRAC = 0.5              # of the window: bigger elements are panes / containers, not platforms


class UIASource:
    def __init__(self):
        self.lock = threading.Lock()
        self.targets = []            # [(hwnd, rect, class)] chosen by the main thread, frontmost first
        self.results = {}            # hwnd -> {'rect': window rect at scan, 'els': [(ctype, l, t, r, b)], 'doc': rect}
        self.error = None
        self.ok = False
        self.scan_ms = {}

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def set_targets(self, targets):
        with self.lock:
            self.targets = list(targets)

    def snapshot(self):
        with self.lock:
            return dict(self.results)

    # ------------------------------------------------------------------ worker thread
    def _run(self):
        try:
            import comtypes
            import comtypes.client
            try:
                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            except OSError:
                pass                                 # comtypes already initialised COM for this thread
            comtypes.client.GetModule('UIAutomationCore.dll')
            from comtypes.gen import UIAutomationClient as U
            ua = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
            types = [U.UIA_ButtonControlTypeId, U.UIA_MenuItemControlTypeId, U.UIA_TabItemControlTypeId,
                     U.UIA_ListItemControlTypeId, U.UIA_HyperlinkControlTypeId, U.UIA_ImageControlTypeId,
                     U.UIA_TreeItemControlTypeId, U.UIA_CheckBoxControlTypeId, U.UIA_SplitButtonControlTypeId,
                     U.UIA_DataItemControlTypeId, U.UIA_ComboBoxControlTypeId, U.UIA_RadioButtonControlTypeId,
                     U.UIA_HeaderItemControlTypeId]
            cond = ua.CreateOrConditionFromArray([ua.CreatePropertyCondition(U.UIA_ControlTypePropertyId, t)
                                                  for t in types])
            doc_cond = ua.CreatePropertyCondition(U.UIA_ControlTypePropertyId, U.UIA_DocumentControlTypeId)
            cr = ua.CreateCacheRequest()
            for p in (U.UIA_BoundingRectanglePropertyId, U.UIA_ControlTypePropertyId, U.UIA_IsOffscreenPropertyId):
                cr.AddProperty(p)
            self.ok = True
        except Exception as e:                       # comtypes missing / UIA unavailable: windows-only fallback
            self.error = repr(e)
            return
        while True:
            with self.lock:
                targets = list(self.targets)
            seen = set()
            for hwnd, rect, cls in targets[:MAX_WINDOWS]:
                seen.add(hwnd)
                t0 = time.perf_counter()
                els, doc = [], None
                try:
                    root = ua.ElementFromHandle(hwnd)
                    arr = root.FindAllBuildCache(U.TreeScope_Descendants, cond, cr)
                    for i in range(min(arr.Length, 4 * MAX_ELEMENTS)):
                        e = arr.GetElement(i)
                        if e.CachedIsOffscreen:
                            continue
                        b = e.CachedBoundingRectangle
                        els.append((int(e.CachedControlType), b.left, b.top, b.right, b.bottom))
                    if cls == 'Chrome_WidgetWin_1':
                        d = root.FindFirstBuildCache(U.TreeScope_Descendants, doc_cond, cr)
                        if d is not None:
                            b = d.CachedBoundingRectangle
                            if b.right - b.left > 50 and b.bottom - b.top > 50:
                                doc = (b.left, b.top, b.right, b.bottom)
                except Exception:
                    continue                          # window closed or not accessible: try again next round
                with self.lock:
                    self.results[hwnd] = {'rect': rect, 'els': els, 'doc': doc, 't': time.monotonic()}
                self.scan_ms[hwnd] = (time.perf_counter() - t0) * 1000
            with self.lock:
                for h in [h for h in self.results if h not in seen]:
                    del self.results[h]
            time.sleep(SCAN_EVERY_S)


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


def colliders_for_window(hwnd, res, cur_rect, covers, scale):
    """Colliders (game px) for one window's UIA elements, shifted by how far the window moved since the scan."""
    dx, dy = cur_rect[0] - res['rect'][0], cur_rect[1] - res['rect'][1]
    L, T, R, B = cur_rect
    area = max(1, (R - L) * (B - T))
    src = 'uia:%d' % hwnd
    out, seen = [], []
    els = sorted(res['els'], key=lambda e: -(e[3] - e[1]))
    for i, (ct, l, t, r, b) in enumerate(els):
        l, t, r, b = l + dx, t + dy, r + dx, b + dy
        if r - l < MIN_W or b - t < MIN_H or (r - l) * (b - t) > MAX_AREA_FRAC * area:
            continue
        l, r = max(l, L), min(r, R)
        if r - l < MIN_W or not (T <= t <= B):
            continue
        if any(abs(s[1] - t) <= 3 and min(s[2], r) - max(s[0], l) > 0.8 * min(s[2] - s[0], r - l) for s in seen):
            continue
        seen.append((l, t, r))
        key = '%d.%d.%d' % (ct, l - dx, t - dy)            # stable while the window only moves
        for k, (a, c) in enumerate(_uncovered(l, r, t, covers)):
            out.append(C.platform('%s.%d' % (key, k), src, a / scale, t / scale, c / scale, t / scale,
                                  meta={'uia': ct}))
        if T <= b <= B:
            for k, (a, c) in enumerate(_uncovered(l, r, b, covers)):
                out.append(C.Collider('%s.b%d' % (key, k), src, 'anchor', (a / scale, b / scale, c / scale,
                                                                          b / scale), meta={'uia': ct}))
        if len(seen) >= MAX_ELEMENTS:
            break
    return out
