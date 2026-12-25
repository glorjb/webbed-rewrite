"""Desktop Playground prototype: the original spider living on the Windows desktop.

    python -m desktop [--scale 3] [--assets <local extraction>] [--controls]

One transparent, frameless, always-on-top, CLICK-THROUGH overlay per monitor. The spider walks on the monitors' work
areas and on application windows (their top edges are floors, their sides walls); windows it stands on carry it.

Global hotkeys (RegisterHotKey; they never reach other programs):
    Ctrl+Alt+C   control mode on/off. In control mode the overlays take keyboard and mouse on every monitor:
                 A/D or arrows walk, Space/W/Up jump, hold the left mouse button (or E, F, Shift) to grapple at the
                 cursor, hold the right mouse button (or Q) to weave a permanent web (release to fix it where the
                 spider is), hold R or the middle mouse button to fire laser eyes (they cut woven strands), X clears
                 all webs, S/Down drops through a ledge; Esc or Ctrl+Alt+C leaves control
                 mode and clicks reach your windows again.
    Ctrl+Alt+S   summon: drop the spider at the mouse cursor
    Ctrl+Alt+D   debug view: collision geometry (windows, page elements from the browser bridge, anchors)
    Ctrl+Alt+V   sound on/off
    Ctrl+Alt+Q   quit

The spider icon next to the clock opens a menu and the settings window (desktop/panel.py).
"""
import argparse
import ctypes
import math
import os
import sys
import time
from ctypes import wintypes

from PySide6 import QtCore, QtGui, QtWidgets

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from desktop import sprites as SP             # noqa: E402
from desktop import winenv as WE              # noqa: E402
from desktop.spider import Spider, World, Input, LEGSPAN, R   # noqa: E402
from desktop.browser_bridge import BrowserSource          # noqa: E402
from desktop import uia_source as UIA                      # noqa: E402
from desktop import skateboard as SK                       # noqa: E402
from desktop import vision as VIS                          # noqa: E402
from desktop import screencap as CAP                       # noqa: E402
from desktop import audio as AU                            # noqa: E402
from desktop import particles as PT                        # noqa: E402
from desktop import settings as ST                         # noqa: E402
from desktop import webstore                               # noqa: E402
from desktop import panel                                  # noqa: E402

user32 = ctypes.windll.user32
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.restype = ctypes.c_long
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT, WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x20, 0x80000, 0x80, 0x08000000
WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
HOTKEYS = {1: ('C', 'controls'), 2: ('Q', 'quit'), 3: ('S', 'summon'), 4: ('D', 'debug'), 5: ('B', 'board'),
           6: ('V', 'mute')}
MAX_BOARDS = 3
SWP_NOZORDER, SWP_NOACTIVATE = 0x4, 0x10
WINDOW_REFRESH_MS = 100
SAVE_WEBS_MS = 10000       # webs are saved this often (when changed) and on quitting
RESTORE_WAIT_S = 15.0      # how long saved webs wait for their windows and pages before the rest is put back
ALREADY_RUNNING = 3        # exit code of a second copy
WIN_MASS_KG = 2.0          # DESKTOP: how heavy a window is for webs / the grapple
WIN_FRICTION_N = 3.0       # DESKTOP: pull below this does not move a window
WIN_DAMP = 0.85            # DESKTOP: per-frame velocity damping (windows slide, then stop)

K = QtCore.Qt
KEYMAP = {K.Key_A: 'left', K.Key_Left: 'left', K.Key_D: 'right', K.Key_Right: 'right', K.Key_Space: 'jump',
          K.Key_W: 'up', K.Key_Up: 'up', K.Key_E: 'web', K.Key_F: 'web', K.Key_Shift: 'web',
          K.Key_S: 'down', K.Key_Down: 'down', K.Key_Q: 'weave', K.Key_X: 'clear_webs', K.Key_T: 'trick',
          K.Key_B: 'board', K.Key_R: 'laser'}


def dashed(color, width):
    """Debug lines are dashed (50 % gaps): the visual checks see the overlay too (Windows includes layered windows in
    screen copies) and must not mistake the debug drawing for continuous surfaces."""
    pen = QtGui.QPen(color, width)
    pen.setDashPattern([3, 3])
    return pen


class Overlay(QtWidgets.QWidget):
    """One monitor's click-through layer; draws the part of the scene that falls on its monitor."""
    def __init__(self, app, screen, mon):
        super().__init__(None, K.FramelessWindowHint | K.WindowStaysOnTopHint | K.Tool)
        self.appctl, self.screen_, self.mon = app, screen, mon
        self.setAttribute(K.WA_TranslucentBackground)
        self.setAttribute(K.WA_ShowWithoutActivating)
        self.setFocusPolicy(K.StrongFocus)
        self.setScreen(screen)
        self.setGeometry(screen.geometry())

    def place(self):
        """Pin the window to the monitor's physical rectangle (mixed-DPI setups)."""
        l, t, r, b = self.mon['rect']
        user32.SetWindowPos(int(self.winId()), None, l, t, r - l, b - t, SWP_NOZORDER | SWP_NOACTIVATE)
        self.set_click_through(True, activatable=False)

    def set_click_through(self, on, activatable=False):
        hwnd = int(self.winId())
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_LAYERED | WS_EX_TOOLWINDOW
        ex = ex | WS_EX_TRANSPARENT if on else ex & ~WS_EX_TRANSPARENT
        ex = ex & ~WS_EX_NOACTIVATE if activatable else ex | WS_EX_NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)

    def dpr(self):
        return self.screen_.devicePixelRatio()

    def to_logical(self, r):
        """Physical virtual-desktop QRectF -> this widget's logical QRect."""
        l, t = self.mon['rect'][0], self.mon['rect'][1]
        d = self.dpr()
        return QtCore.QRectF((r.left() - l) / d, (r.top() - t) / d, r.width() / d, r.height() / d) \
            .toAlignedRect().adjusted(-2, -2, 2, 2)

    def nativeEvent(self, event_type, message):
        try:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self.appctl.hotkey(HOTKEYS.get(int(msg.wParam), (None, None))[1])
                return True, 0
        except (TypeError, ValueError):
            pass
        return super().nativeEvent(event_type, message)

    def mousePressEvent(self, e):
        if e.button() == K.LeftButton:
            self.appctl.mouse_web = True              # grapple
        elif e.button() == K.RightButton:
            self.appctl.mouse_weave = True            # weave a permanent web
        elif e.button() == K.MiddleButton:
            self.appctl.mouse_laser = True            # laser eyes

    def mouseReleaseEvent(self, e):
        if e.button() == K.LeftButton:
            self.appctl.mouse_web = False
        elif e.button() == K.RightButton:
            self.appctl.mouse_weave = False
        elif e.button() == K.MiddleButton:
            self.appctl.mouse_laser = False

    def keyPressEvent(self, e):
        self.appctl.key(e, True)

    def keyReleaseEvent(self, e):
        self.appctl.key(e, False)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        try:
            p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
            # control mode: a fill of alpha 1 (invisible) makes the whole monitor receive mouse clicks
            p.fillRect(e.rect(), QtGui.QColor(0, 0, 0, 1 if self.appctl.controls else 0))
            p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, False)
            d = self.dpr()
            p.scale(1 / d, 1 / d)
            p.translate(-self.mon['rect'][0], -self.mon['rect'][1])
            self.appctl.paint_scene(p)
        finally:
            p.end()                                   # always close the painter, or every later paint fails


class App:
    def __init__(self, qapp, scale, assets, debug_boxes=False, use_vision=False, use_uia=True, sound=True,
                 settings=None):
        self.qapp = qapp
        self.settings = settings or ST.Settings()
        self.K = float(scale)                       # physical pixels per game pixel
        self.debug_boxes = debug_boxes
        names = list(SP.SKIN0.values())
        self.spr = SP.load_sprites(assets, names, QtGui.QPixmap)
        self.k = {key: self.spr[n] for key, n in SP.SKIN0.items()}
        try:                                          # web node sprite drawn at strand ends (draw_spider uses sWebNode)
            self.node = SP.load_sprites(assets, ['sWebNode'], QtGui.QPixmap)['sWebNode']
            cs = SP.load_sprites(assets, ['sCursor', 'sCursorLarge'], QtGui.QPixmap)
            self.cursor_spr = (cs['sCursor'], cs['sCursorLarge'])
            bs = SP.load_sprites(assets, ['sSkateboard', 'sSkateboardWheel'], QtGui.QPixmap)
            self.board_spr = (bs['sSkateboard'], bs['sSkateboardWheel'])
        except (KeyError, FileNotFoundError):
            self.node = None
            self.cursor_spr = None
            self.board_spr = None
        try:                                          # laser eyes: oBullet / oBulletImpact sprites
            ls = SP.load_sprites(assets, ['sBullet', 'sBulletImpact'], QtGui.QPixmap)
            self.laser_spr = (ls['sBullet'], ls['sBulletImpact'])
        except (KeyError, FileNotFoundError):
            self.laser_spr = None
        try:
            self.spark_spr = SP.load_sprites(assets, ['sSpark'], QtGui.QPixmap)['sSpark']
        except (KeyError, FileNotFoundError):
            self.spark_spr = None
        self.spark_tints = {}
        self.cross = None                            # crosshair: eases toward the predicted web hit (lerp, L170)
        self.mouse = None
        self.mons = WE.monitors()
        self.overlays = []
        self.make_overlays()
        self.world = World(self.room_works())
        self.spider = Spider(self.world)
        self.controls = False
        self.mouse_web = False
        self.mouse_weave = False
        self.mouse_laser = False
        self.held = set()
        self.jump_latch = False
        self.last_t = time.perf_counter()
        self.acc = 0.0
        self.dirty = None
        self.fps_frames, self.fps_t, self.fps = 0, time.perf_counter(), 0.0
        self.tops, self.viewports = [], []
        self.browser = BrowserSource(self.world, self.K)
        self.capture = VIS.ScreenCache(CAP.grab_bgra, self.mons)
        self.vision = VIS.VisualCheck(self.capture.grab)
        self.rect_finder = VIS.RectDetector(self.capture, self.mons) if use_vision else None
        self.mixer = AU.Mixer()
        self.mixer.master = self.settings['volume']
        self.sfx = AU.Sfx(self.mixer)
        self.assets = assets
        self.audio_out = None
        self.set_muted(not sound)
        self.webs_path = os.path.join(ST.local_dir(), 'webs.json')
        self.pending_webs, self.restore_until, self.webs_saved = [], 0.0, None
        self.tray = None
        self._rects_seen = None
        self.use_uia, self.uia_started = use_uia, False
        self.vision_cands = {}
        self.use_vision = use_vision
        if use_vision:                                # EXPERIMENTAL pixel checks; the default trusts the app sources
            self.world.filter = self.visual_filter
        self.uia = UIA.UIASource()
        self.uia_sources = set()
        self.uia_tops = set()
        self.last_debug_paint = 0.0
        self.win_vel, self.win_rem = {}, {}
        self.fs_mons = set()                          # monitors whose overlay is hidden for a fullscreen program
        self.last_sig = None                          # scene signature of the last repaint

    def set_muted(self, on):
        """The sounds are loaded when they are first needed, so starting muted costs nothing."""
        self.sfx.muted = on
        if on:
            self.mixer.voices = []
        elif self.audio_out is None:
            got = AU.load_sounds(self.mixer, self.assets, self.sfx.all_names())
            self.audio_out = AU.QtOutput(self.mixer, self.qapp)
            print('sound: %d/%d effects loaded%s' % (len(got), len(self.sfx.all_names()), (
                ', OFF (%s)' % self.audio_out.error) if self.audio_out.error else ''), flush=True)

    def icon(self):
        """The spider's own face, from the local extraction."""
        def canvas():
            img = QtGui.QImage(64, 64, QtGui.QImage.Format_ARGB32_Premultiplied)
            img.fill(0)
            return img
        face = canvas()
        p = QtGui.QPainter(face)
        for s in (self.k['head_top'], self.k['head']):
            p.drawPixmap(QtCore.QPointF(32 - s.ox, 32 - s.oy), s.frames[0])
        p.end()
        box = QtGui.QRegion(QtGui.QBitmap.fromImage(face.createAlphaMask())).boundingRect()
        z = max(1, 64 // max(box.width(), box.height(), 1))      # whole pixels stay crisp
        out = canvas()
        p = QtGui.QPainter(out)
        p.drawImage(QtCore.QRect((64 - box.width() * z) // 2, (64 - box.height() * z) // 2,
                                 box.width() * z, box.height() * z), face, box)
        p.end()
        return QtGui.QIcon(QtGui.QPixmap.fromImage(out))

    # ------------------------------------------------------------------ settings
    def change(self, name, value):
        """A setting changed by the user (settings window, menu, hotkey): apply it now and save it."""
        self.settings.set(name, value)
        value = self.settings[name]
        if name == 'mute':
            self.set_muted(value)
        elif name == 'volume':
            self.mixer.master = value
        elif name == 'uia':
            self.set_uia(value)
        elif name == 'scale':
            self.set_scale(value)
        if self.tray is not None:
            self.tray.sync()

    def set_uia(self, on):
        self.use_uia = on
        if on:
            if not self.uia_started:
                self.uia_started = True
                self.uia.start()
            return
        self.uia.set_targets([])                      # the reader idles
        for src in self.uia_sources:
            self.world.clear_source(src)
            self.vision_cands.pop(src, None)
        self.uia_sources, self.uia_tops = set(), set()

    def set_scale(self, k):
        """Zoom in or out: windows, webs, boards and the spider stay where they are on the screen."""
        if k == self.K:
            return
        webs, f, sp, w = self.saved_webs(), self.K / k, self.spider, self.world
        self.K = self.browser.scale = k
        w.works = [tuple(map(float, v)) for v in self.room_works()]
        for src in list(w.sources):
            w.clear_source(src)
        w.moved.clear()
        w.stamp.clear()
        w.boards = []                                 # their size on the desktop changed: drop new ones
        self.win_vel, self.win_rem, self._rects_seen = {}, {}, None
        self.browser.active, self.browser.matched_tops = set(), set()
        room = w.work_of(sp.x * f, sp.y * f)
        self.spider = Spider(w, x=min(max(sp.x * f, room[0] + R), room[2] - R),
                             y=min(max(sp.y * f, room[1] + R), room[3] - R))
        self.put_back(webs)
        self.cross = self.last_sig = self.dirty = None
        self.refresh_windows()
        self.update_all()

    # ------------------------------------------------------------------ saved webs
    def surface_token(self, source, cid):
        """Identity of the window behind a collider source, or None if it has none worth remembering."""
        if source == 'windows':
            hwnd = int(str(cid).split('.')[0])
        elif source.startswith('uia:'):
            hwnd = int(source.split(':')[1])
        else:
            hwnd = self.browser.top_of.get(source)
        return WE.window_token(hwnd) if hwnd else None

    def saved_webs(self):
        """The webs as they are now, with those still waiting for their windows."""
        return webstore.snapshot(self.spider.weaver, self.world, self.K, self.surface_token) + self.pending_webs

    def put_back(self, webs):
        self.pending_webs = list(webs)
        self.restore_until = time.monotonic() + RESTORE_WAIT_S

    def restore_webs(self):
        if not self.pending_webs:
            return
        late = time.monotonic() > self.restore_until
        left = [w for w in self.pending_webs
                if not webstore.restore(w, self.spider.weaver, self.world, self.K, self.surface_token, late)]
        if len(left) != len(self.pending_webs):
            self.pending_webs = left
            self.update_all()

    def save_webs(self):
        if not self.settings['keep_webs']:
            return
        webs = self.saved_webs()
        if webs != self.webs_saved and ST.write_json(self.webs_path, {'version': webstore.VERSION, 'webs': webs}):
            self.webs_saved = webs

    def clear_webs(self):
        self.pending_webs = []
        self.spider.weaver.clear(self.world)
        self.update_all()

    def respawn(self):
        """The spider drops in again at the starting point; its webs stay."""
        self.spider = Spider(self.world, weaver=self.spider.weaver)
        self.update_all()

    def make_overlays(self):
        self.overlays = [Overlay(self, self.screen_for(self.qapp, mo), mo) for mo in self.mons]
        self.primary = next((o for o, mo in zip(self.overlays, self.mons) if mo['primary']), self.overlays[0])

    def room_works(self):
        return [tuple(v / self.K for v in mo['work']) for mo in sorted(self.mons, key=lambda m: not m['primary'])]

    def show_overlays(self):
        for o in self.overlays:
            o.show()
            o.place()
        hwnd = int(self.primary.winId())
        for i, (key, _) in HOTKEYS.items():
            if not user32.RegisterHotKey(hwnd, i, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord(key)):
                print('WARNING: Ctrl+Alt+%s is already taken by another program' % key, flush=True)
        self.exclude = {int(o.winId()) for o in self.overlays}

    def display_sig(self):
        """Monitor layout as Windows (physical rectangles, work areas) and Qt (geometry, scale) see it."""
        mons = WE.monitors()
        qt = tuple(sorted((s.geometry().getRect(), s.devicePixelRatio()) for s in self.qapp.screens()))
        return mons, (tuple((m['rect'], m['work'], m['primary']) for m in mons), qt)

    def check_displays(self):
        """Monitors plugged in or out, rearranged, rescaled (DPI), or the taskbar moved: rebuild the overlays and the
        room. The spider, its webs and the boards stay; a spider left outside the new room drops in again."""
        try:
            mons, sig = self.display_sig()
        except OSError:
            return
        if sig == self.disp_sig or not mons:
            return
        first = self.disp_sig is None
        self.disp_sig = sig
        if first:
            return
        if self.controls:
            self.set_controls(False)
        self.stop()                                   # hotkeys belong to the old primary overlay
        for o in self.overlays:
            o.hide()
            o.deleteLater()
        self.mons = mons
        self.make_overlays()
        self.show_overlays()
        self.world.works = [tuple(map(float, w)) for w in self.room_works()]
        if hasattr(self.capture, 'mons'):
            self.capture.mons = mons
        self.fs_mons, self.last_sig, self.dirty = set(), None, None
        sp = self.spider
        if not self.world.inside_room(sp.x, sp.y):
            self.spider = Spider(self.world, weaver=sp.weaver)                # spawn point of the new room
        self.refresh_windows()
        self.update_all()
        print('displays changed: %d monitor(s) %s' % (len(mons), [m['rect'] for m in mons]), flush=True)

    @staticmethod
    def screen_for(qapp, mo):
        """The QScreen of a monitor. Matched by position: Qt keeps each screen's native top-left (and scales only
        its size), while its name is often the model (e.g. LS24F32xG), not the Windows device name."""
        l, t = mo['rect'][0], mo['rect'][1]
        for scr in qapp.screens():
            g = scr.geometry()
            if (g.x(), g.y()) == (l, t) or scr.name() == mo['device']:
                return scr
        w, h = mo['rect'][2] - l, mo['rect'][3] - t
        return min(qapp.screens(), key=lambda s: abs(s.geometry().x() - l) + abs(s.geometry().y() - t)
                   + abs(s.size().width() * s.devicePixelRatio() - w))

    def start(self):
        self.show_overlays()
        self.disp_sig = None
        self.check_displays()                         # remember the layout we started with
        self.dtimer = QtCore.QTimer()
        self.dtimer.timeout.connect(self.check_displays)
        self.dtimer.start(1000)
        for sig in (self.qapp.screenAdded, self.qapp.screenRemoved):
            sig.connect(lambda *_: QtCore.QTimer.singleShot(300, self.check_displays))
        if self.browser.server.start():
            print('browser bridge listening on 127.0.0.1:%d' % self.browser.server.port, flush=True)
        else:
            print('browser bridge NOT available (%s); outer windows only' % self.browser.server.error, flush=True)
        self.set_uia(self.use_uia)
        if self.use_vision:
            self.capture.start()
            self.vision.start()
        if self.rect_finder:
            self.rect_finder.start()
        if self.settings['keep_webs']:
            self.put_back(webstore.load(ST.read_json(self.webs_path)))
        self.refresh_windows()
        self.stimer = QtCore.QTimer()
        self.stimer.timeout.connect(self.save_webs)
        self.stimer.start(SAVE_WEBS_MS)
        self.qapp.setQuitOnLastWindowClosed(False)    # closing the settings window must not end the app
        self.tray = panel.Tray(self)
        self.wtimer = QtCore.QTimer()
        self.wtimer.timeout.connect(self.refresh_windows)
        self.wtimer.start(WINDOW_REFRESH_MS)
        self.timer = QtCore.QTimer()
        self.timer.setTimerType(K.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(8)

    def stop(self):
        hwnd = int(self.primary.winId())
        for i in HOTKEYS:
            user32.UnregisterHotKey(hwnd, i)

    # ------------------------------------------------------------------ desktop
    def refresh_windows(self):
        try:
            tops = WE.toplevels(exclude=self.exclude, mons=self.mons)
            self.viewports = WE.browser_viewports(tops)
        except OSError:
            return
        self.tops = tops
        self.set_fullscreen({i for t in tops for i in t.get('fullscreen', ())})
        if self.rect_finder:
            rects = self.rect_finder.snapshot()
            if rects != self._rects_seen:
                self._rects_seen = rects
                self.world.set_source('vision', VIS.rect_colliders(rects, self.K))
        if self.use_uia:
            own = self.tray.own_windows() if self.tray is not None else ()
            self.uia.set_targets([(t['hwnd'], t['rect'], t['class']) for t in tops
                                  if not t['tool'] and not t.get('fullscreen') and t['hwnd'] not in own])
            self.update_uia()
        self.rebuild_windows()
        self.restore_webs()

    def set_fullscreen(self, mons):
        """Hide the overlay of every monitor a fullscreen window (game, video, presentation) fills, and show it again
        when that window leaves fullscreen. The spider keeps living; only the drawing on that monitor stops, so
        nothing of ours sits on top of the fullscreen program."""
        if mons == self.fs_mons:
            return
        for i, o in enumerate(self.overlays):
            if i in mons and i not in self.fs_mons:
                o.hide()
            elif i not in mons and i in self.fs_mons:
                o.show()
                o.place()
                if self.controls:
                    o.set_click_through(False, activatable=True)
                o.update()
        print('fullscreen program on monitor(s) %s: overlay hidden there' % sorted(mons) if mons
              else 'fullscreen ended: overlays shown', flush=True)
        self.fs_mons = set(mons)

    def visual_filter(self, source, cols):
        """World hook: page / app edges count only where the screen shows an edge (desktop/vision.py)."""
        if source in ('webs', 'vision'):              # own strands / already visual edges: no second check
            return cols
        kept, cands = VIS.filter_colliders(cols, self.vision, self.K)
        self.vision_cands[source] = cands
        return kept

    def update_uia(self):
        """UI Automation elements of application windows -> platforms + anchors (browser windows that are covered by
        the DOM bridge are skipped, their page is already a source)."""
        res = self.uia.snapshot()
        live, tops_used = set(), set()
        for z, t in enumerate(self.tops):
            r = res.get(t['hwnd'])
            if r is None or t['hwnd'] in self.browser.matched_tops:
                continue
            covers = [u['rect'] for u in self.tops[:z] if not u['tool']]
            cols = UIA.colliders_for_window(t['hwnd'], r, t['rect'], covers, self.K)
            if cols:
                src = 'uia:%d' % t['hwnd']
                self.world.set_source(src, cols)
                self.world.frames[src] = (t['rect'][0] / self.K, t['rect'][1] / self.K, 0.0,
                                          r.get('scroll', 0.0) / self.K)     # scroll-proof web ends
                live.add(src)
                tops_used.add(t['hwnd'])
        for src in self.uia_sources - live:
            self.world.clear_source(src)
            self.vision_cands.pop(src, None)
        for src in [s for s in self.vision_cands if s.startswith('browser:') and s not in self.browser.active]:
            del self.vision_cands[src]
        self.vision.set_candidates([c for cs in self.vision_cands.values() for c in cs])
        self.uia_sources, self.uia_tops = live, tops_used

    def rebuild_windows(self):
        """Every visible, non-maximised application window: its top and bottom edges are one-way ledges (stand on
        top, jump up through the bottom into the window and stand inside on it), its sides are web anchors, and its
        rectangle is an obstacle webs bend round. DESKTOP."""
        from desktop import colliders as CL
        cols, obstacles = [], {}
        for t in self.tops:
            if t['maximized'] or t['tool']:
                continue
            l, tp, r, b = (v / self.K for v in t['rect'])
            h = t['hwnd']
            cols.append(CL.platform('%d.t' % h, 'windows', l, tp, r, tp))
            cols.append(CL.platform('%d.b' % h, 'windows', l, b, r, b))
            cols.append(CL.Collider('%d.l' % h, 'windows', 'anchor', (l, tp, l, b)))
            cols.append(CL.Collider('%d.r' % h, 'windows', 'anchor', (r, tp, r, b)))
            obstacles[('windows', '%d.t' % h)] = (l, tp, r, b)
        self.world.set_source('windows', cols)
        self.world.obstacles = obstacles

    # ------------------------------------------------------------------ input
    def hotkey(self, what):
        if what == 'quit':
            print('quit', flush=True)
            self.qapp.quit()
        elif what == 'controls':
            self.set_controls(not self.controls)
        elif what == 'debug':
            self.debug_boxes = not self.debug_boxes
            print('debug view', 'ON' if self.debug_boxes else 'OFF', '- browser tabs:', self.browser.status,
                  '- UI Automation:', 'unavailable (%s)' % self.uia.error if self.uia.error else
                  {h: len(r['els']) for h, r in self.uia.snapshot().items()},
                  '- visual check: %d verdicts, %d kept, last pass %.0f ms%s' % (
                      len(self.vision.verdicts), sum(1 for v in self.vision.verdicts.values() if v[0]),
                      self.vision.last_ms, (' ERROR ' + self.vision.error) if self.vision.error else ''), flush=True)
            self.update_all()
        elif what == 'board':
            self.spawn_board()
        elif what == 'mute':
            self.change('mute', not self.sfx.muted)
            print('sound', 'OFF' if self.sfx.muted else 'ON', flush=True)
        elif what == 'summon':
            c = self.cursor_game()
            self.spider = Spider(self.world, x=c[0], y=c[1], weaver=self.spider.weaver)
            self.update_all()

    def spawn_board(self):
        """A skateboard drops at the mouse cursor (Ctrl+Alt+B, or B in control mode); at most MAX_BOARDS."""
        c = self.cursor_game()
        self.world.boards.append(SK.Skateboard(c[0], c[1]))
        while len(self.world.boards) > MAX_BOARDS:
            old = self.world.boards.pop(0)
            if self.spider.riding is old:
                self.spider.dismount()
        self.update_all()

    def set_controls(self, on):
        """Control mode is the deliberate interaction mode: the overlays take keyboard AND mouse (click = web) on
        every monitor until Ctrl+Alt+C / Esc. Off: fully click-through."""
        self.controls = on
        for o in self.overlays:
            o.set_click_through(not on, activatable=on)
        if on:
            o = self.primary
            ok = bool(user32.SetForegroundWindow(int(o.winId())))
            o.activateWindow()
            o.setFocus()
            if not ok and WE.foreground() not in self.overlay_hwnds():
                print('control mode: Windows refused keyboard focus; click anywhere to give it focus', flush=True)
        else:
            self.held.clear()
            self.mouse_web = False
            self.mouse_weave = False
            self.mouse_laser = False
        self.update_all()
        print('control mode', 'ON (keyboard + mouse: click/hold = web, Ctrl+Alt+C or Esc to leave)' if on else 'OFF',
              '- spider at (%.0f, %.0f) game px, %s' % (self.spider.x, self.spider.y, self.spider.state()), flush=True)

    def key(self, e, down):
        if e.isAutoRepeat():
            return
        if down and e.key() == K.Key_Escape:
            self.set_controls(False)
            return
        a = KEYMAP.get(e.key())
        if a:
            (self.held.add if down else self.held.discard)(a)

    def overlay_hwnds(self):
        return {int(o.winId()) for o in self.overlays}

    def cursor_game(self):
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))         # physical (per-monitor DPI aware process)
        return pt.x / self.K, pt.y / self.K

    # ------------------------------------------------------------------ loop
    def tick(self):
        """One timer callback; an unexpected error is logged (rate-limited) and the next frame continues."""
        try:
            self._tick()
        except Exception:
            import traceback
            now = time.monotonic()
            if now - getattr(self, '_last_err', 0.0) > 5.0:
                self._last_err = now
                print('frame error (continuing):', flush=True)
                traceback.print_exc()

    def _tick(self):
        if self.controls and WE.foreground() not in self.overlay_hwnds():
            self.set_controls(False)                  # another program took focus (Alt+Tab, Win key, ...)
        now = time.perf_counter()
        self.acc = min(self.acc + now - self.last_t, 0.1)
        self.last_t = now
        if self.acc < 1 / 60:
            return                                    # the timer runs faster than the 60 Hz physics: nothing due
        inp = Input()
        inp.aim = self.cursor_game()
        if self.controls:
            self.update_crosshair(inp.aim)            # the crosshairs are only drawn in control mode
        else:
            self.mouse, self.cross = inp.aim, None
        if self.controls:
            inp.hm = ('right' in self.held) - ('left' in self.held)
            inp.vm = ('down' in self.held) - ('up' in self.held)
            j = 'jump' in self.held or ('up' in self.held and self.spider.cling is None
                                        and self.spider.weaver.rope is None)
            inp.jump_pressed = j and not self.jump_latch
            self.jump_latch = j
            inp.grapple = 'web' in self.held or self.mouse_web
            inp.down = 'down' in self.held
            inp.weave = 'weave' in self.held or self.mouse_weave
            inp.trick = 'trick' in self.held
            inp.laser = 'laser' in self.held or self.mouse_laser
            if 'board' in self.held:
                self.held.discard('board')
                self.spawn_board()
            if 'clear_webs' in self.held:
                self.held.discard('clear_webs')
                self.clear_webs()
        docs = {h: r['doc'] for h, r in self.uia.snapshot().items() if r.get('doc')}
        if self.browser.update(self.tops, self.viewports, docs):
            self.rebuild_windows()
        self.pull_windows()
        stepped = False
        while self.acc >= 1 / 60:
            self.step_boards(inp)
            n_ev = len(self.spider.weaver.events)
            self.spider.step(inp)
            self.sfx.step(self.spider, self.spider.weaver.events[n_ev:])
            inp.jump_pressed = False
            self.acc -= 1 / 60
            stepped = True
        if stepped:
            wv = self.spider.weaver
            if wv.events:                                                # strands made / snapped: repaint all
                for ev in wv.events:
                    if ev[0] == 'snap':
                        print('web snapped (%s)' % ev[2], flush=True)
                wv.events = []
                self.update_all()
            sig = self.scene_sig()
            if sig != self.last_sig:                  # a still scene is not repainted (the spider idles a lot)
                self.last_sig = sig
                r = self.scene_rect()
                u = r.united(self.dirty) if self.dirty is not None else r
                self.dirty = r
                for o in self.overlays:
                    mr = QtCore.QRectF(*o.mon['rect'][:2], o.mon['rect'][2] - o.mon['rect'][0],
                                       o.mon['rect'][3] - o.mon['rect'][1])
                    if mr.intersects(u):
                        o.update(o.to_logical(u.intersected(mr)))
            if self.debug_boxes and now - self.last_debug_paint > 0.1:
                self.last_debug_paint = now
                self.update_all()
            self.fps_frames += 1
            if now - self.fps_t >= 1:
                self.fps = self.fps_frames / (now - self.fps_t)
                self.fps_frames, self.fps_t = 0, now

    def step_boards(self, inp):
        """Skateboards: the rider's weight presses on the deck where it stands; the rider's input pushes."""
        sp = self.spider
        for b in self.world.boards:
            hm = 0
            if sp.riding is b:
                hm = inp.hm
                if b.ground_factor > 0:                      # the rider presses on a supported board only
                    b.apply_force(0.0, SK.m.player_mass_kg() * SK.m.GRAVITY_MPS2[1], sp.x, sp.y + 11)
            b.step(self.world, push_hm=hm)
        self.world.set_source(SK.SOURCE, [c for b in self.world.boards for c in b.colliders()])

    def pull_windows(self):
        """Webs (and the grapple) pull windows: each window is a heavy body (WIN_MASS) with Coulomb friction; when the
        pull beats friction it slides, moved with SetWindowPos (no resize, no activation, no z-order change).
        Never: maximised windows, our overlays, or a window while the mouse button is held outside control mode
        (the user may be dragging it). DESKTOP."""
        pulls = dict(getattr(self.world, 'web_pull', {}) or {})
        sp = self.spider
        e = sp.anchor_end
        if e is not None and getattr(e, 'key', None) and e.key[0] == 'windows' and sp.forces.get('grapple'):
            gx, gy = sp.forces['grapple']
            wid = str(e.key[1]).split('.')[0]
            f = pulls.get(wid, (0.0, 0.0))
            pulls[wid] = (f[0] - gx, f[1] - gy)
        if not self.controls and user32.GetAsyncKeyState(0x01) & 0x8000:
            self.win_vel = {}
            return
        vel = getattr(self, 'win_vel', {})
        tops = {str(t['hwnd']): t for t in self.tops if not t['maximized'] and not t['tool']}
        h = 1 / 60
        for wid in set(vel) | set(pulls):
            t = tops.get(wid)
            if t is None:
                vel.pop(wid, None)
                continue
            fx, fy = pulls.get(wid, (0.0, 0.0))
            vx, vy = vel.get(wid, (0.0, 0.0))
            f = math.hypot(fx, fy)
            if f <= WIN_FRICTION_N and math.hypot(vx, vy) < 1.0:
                vel.pop(wid, None)
                continue
            if f > 0:                                        # friction opposes the pull
                k = max(0.0, f - WIN_FRICTION_N) / f
                fx, fy = fx * k, fy * k
            vx = (vx + fx / WIN_MASS_KG / 0.03 * h) * WIN_DAMP
            vy = (vy + fy / WIN_MASS_KG / 0.03 * h) * WIN_DAMP
            vel[wid] = (vx, vy)
            dx, dy = vx * h * self.K, vy * h * self.K        # game px -> physical px
            acc = self.win_rem.get(wid, (0.0, 0.0))
            dx, dy = dx + acc[0], dy + acc[1]
            ix, iy = int(dx), int(dy)
            self.win_rem[wid] = (dx - ix, dy - iy)
            if ix or iy:
                l, tp, r, b = t['rect']
                work = next((mo['work'] for mo in self.mons
                             if mo['rect'][0] <= (l + r) / 2 <= mo['rect'][2] and mo['rect'][1] <= (tp + b) / 2 <= mo['rect'][3]),
                            self.mons[0]['work'])
                nx = min(max(l + ix, work[0] - (r - l) + 80), work[2] - 80)
                ny = min(max(tp + iy, work[1]), work[3] - 40)
                if WE.move_window(int(wid), nx, ny):
                    t['rect'] = (nx, ny, nx + (r - l), ny + (b - tp))
        self.win_vel = vel
        if vel:
            self.rebuild_windows()

    def update_crosshair(self, aim):
        """Where a web shot toward the mouse would land now (first surface within max_weave_dist); the big crosshair
        eases toward it like the game's crosshair_x/y (lerp 0.5)."""
        self.mouse = aim
        sp = self.spider
        sx, sy = sp.spinneret()
        dx, dy = aim[0] - sx, aim[1] - sy
        d = math.hypot(dx, dy)
        target = None
        if d > 1:
            rng = 1000.0                                # max_weave_dist (RECOVERED)
            hit = self.world.raycast(sx, sy, sx + dx / d * rng, sy + dy / d * rng)
            if hit:
                target = (hit[0], hit[1])
        if target is None:
            self.cross = None
        elif self.cross is None:
            self.cross = target
        else:
            self.cross = (self.cross[0] + (target[0] - self.cross[0]) * 0.5,
                          self.cross[1] + (target[1] - self.cross[1]) * 0.5)

    def update_all(self):
        for o in self.overlays:
            o.update()

    def scene_sig(self):
        """Everything paint_scene draws, rounded to a tenth of a game pixel / degree: equal signatures draw the same
        picture, so the frame needs no repaint."""
        sp = self.spider

        def q(v):
            return round(v * 10)
        legs = tuple((q(l.foot[0]), q(l.foot[1]), l.rank) for l in sp.legs)
        lines = tuple(tuple(q(v) for v in ln) for ln in sp.weaver.draw_segments() + sp.weaver.strand(sp)
                      + sp.weaver.fading_lines())
        lasers = tuple((q(s.x), q(s.y), sp.lasers.sprite_frame(s)) for s in sp.lasers.shots) +             tuple((q(i[0]), q(i[1]), i[2]) for i in sp.lasers.impacts)
        sparks = tuple((q(s.x), q(s.y), s.age) for s in sp.sparks.items)
        nodes = tuple((q(n.x), q(n.y)) for n in sp.weaver.nodes)
        boards = tuple((q(b.x), q(b.y), q(b.angle), q(b.wheel_rot)) for b in self.world.boards)
        shot = (q(sp.shot['x']), q(sp.shot['y'])) if sp.shot else None
        anchor = (q(sp.anchor[0]), q(sp.anchor[1])) if sp.anchor else None
        hud = None
        if self.controls:
            hud = tuple((q(c[0]), q(c[1])) if c else None for c in (self.cross, self.mouse))
        # the body only leans and breathes by a few pixels: a third of a pixel is one screen pixel
        body = tuple(round(v * 3) for v in sp.body_points())
        palps = tuple(tuple(round(v * 3) for v in a[2:4]) + (round(a[4] / 5),) for a in sp.palps.arms)
        return (q(sp.x), q(sp.y), sp.draw_tilt(), body, palps, sp.lasers.kick(), legs, lines, nodes, boards, shot,
                anchor, self.controls, hud, self.debug_boxes, lasers, sparks)

    def scene_rect(self):
        """Physical-pixel bounding box of everything drawn this frame."""
        sp, S = self.spider, self.K
        pad = LEGSPAN + 26
        r = QtCore.QRectF((sp.x - pad) * S, (sp.y - pad - (14 if self.controls else 0)) * S, 2 * pad * S,
                          (2 * pad + (14 if self.controls else 0)) * S)
        pts = [(sp.shot['x'], sp.shot['y']) if sp.shot else None, sp.anchor]
        for x1, y1, x2, y2 in sp.weaver.strand(sp):
            pts += [(x1, y1), (x2, y2)]
        for pt in pts:
            if pt:
                r = r.united(QtCore.QRectF(min(sp.x, pt[0]) * S - 8, min(sp.y, pt[1]) * S - 8,
                                           abs(pt[0] - sp.x) * S + 16, abs(pt[1] - sp.y) * S + 16))
        lines = sp.weaver.lines() + [ln[:4] for ln in sp.weaver.fading_lines()]   # strands move: repaint their area
        lines += [(s.x - 20, s.y - 20, s.x + 20, s.y + 20) for s in sp.lasers.shots]
        lines += [(i[0] - 14, i[1] - 14, i[0] + 14, i[1] + 14) for i in sp.lasers.impacts]
        if lines:
            xs = [v for ln in lines for v in (ln[0], ln[2])]
            ys = [v for ln in lines for v in (ln[1], ln[3])]
            pad = 34 * S                              # + a plucked web's wobble (draw_rope: at most 32 px)
            r = r.united(QtCore.QRectF(min(xs) * S - pad, min(ys) * S - pad, (max(xs) - min(xs)) * S + 2 * pad,
                                       (max(ys) - min(ys)) * S + 2 * pad))
        for s in sp.sparks.items:
            r = r.united(QtCore.QRectF((s.x - 6) * S, (s.y - 6) * S, 12 * S, 12 * S))
        for b in self.world.boards:
            r = r.united(QtCore.QRectF((b.x - 24) * S, (b.y - 24) * S, 48 * S, 48 * S))
        for c in (self.cross, self.mouse):
            if c and self.controls:
                r = r.united(QtCore.QRectF((c[0] - 36) * S, (c[1] - 36) * S, 72 * S, 72 * S))
        if self.controls:
            r = r.united(QtCore.QRectF((sp.x - 120) * S / 1, (sp.y - pad - 30) * S, 240 * S, 40 * S))
        return r

    # ------------------------------------------------------------------ drawing (physical pixel coordinates)
    def draw(self, p, spr, frame, x, y, xs=1.0, ys=1.0, angle=0.0):
        """draw_sprite_ext in game coordinates (GML angles: counter-clockwise, y down)."""
        S = self.K
        p.save()
        p.translate(x * S, y * S)
        p.rotate(-angle)
        p.scale(xs * S, ys * S)
        p.drawPixmap(QtCore.QPointF(-spr.ox, -spr.oy), spr.frames[frame % len(spr.frames)])
        p.restore()

    def draw_sparks(self, p):
        """sSpark multiplied by the particle's colour (part_type_color3), along its path."""
        p.save()
        p.setOpacity(PT.ALPHA)
        for s in self.spider.sparks.items:
            col = PT.colour(round(s.fraction * 16) / 16)          # 17 tints are plenty; each is made once
            spr = self.spark_tints.get(col)
            if spr is None:
                frames = []
                for f in self.spark_spr.frames:
                    t = QtGui.QPixmap(f)
                    q = QtGui.QPainter(t)
                    q.setCompositionMode(QtGui.QPainter.CompositionMode_SourceIn)     # the sprite is pure white
                    q.fillRect(t.rect(), QtGui.QColor(*col))
                    q.end()
                    frames.append(t)
                spr = self.spark_tints[col] = SP.Sprite('sSpark', frames, self.spark_spr.ox, self.spark_spr.oy)
            self.draw(p, spr, 0, s.x, s.y, 1, 1, s.dir)
        p.restore()

    def paint_debug(self, p):
        """Collision geometry: windows green, page platforms cyan (with source:id), anchor-only edges magenta."""
        S = self.K
        f = QtGui.QFont('Segoe UI')
        f.setPixelSize(11)
        p.setFont(f)
        for c in self.world.colliders():
            g = c.geom
            if c.kind == 'box':
                p.setPen(dashed(QtGui.QColor(0, 255, 0, 170), 2))
                p.drawRect(QtCore.QRectF(g[0] * S, g[1] * S, (g[2] - g[0]) * S, (g[3] - g[1]) * S))
            elif c.kind == 'platform':
                if c.source.startswith('uia:'):
                    col = QtGui.QColor(255, 160, 0, 230)          # UI Automation elements
                elif c.source == 'vision':
                    col = QtGui.QColor(255, 80, 200, 230)         # screen-wide visual edges
                elif c.source == 'webs':
                    continue                                      # drawn as webs
                elif c.source.startswith('browser:'):
                    col = QtGui.QColor(0, 230, 255, 230)          # page elements
                else:
                    col = QtGui.QColor(0, 255, 0, 200)            # window title-bar platforms
                p.setPen(dashed(col, 3))
                p.drawLine(QtCore.QPointF(g[0] * S, g[1] * S), QtCore.QPointF(g[2] * S, g[3] * S))
                if c.source.startswith('browser:'):
                    p.setPen(col)
                    p.drawText(QtCore.QPointF(g[0] * S + 2, g[1] * S - 3), '%s:%s' % (c.source.split(':')[-1], c.cid))
            else:
                p.setPen(dashed(QtGui.QColor(255, 0, 255, 120), 1))
                p.drawLine(QtCore.QPointF(g[0] * S, g[1] * S), QtCore.QPointF(g[2] * S, g[3] * S))
        sp = self.spider
        if sp.anchor:
            p.setPen(QtGui.QPen(QtGui.QColor(255, 60, 60), 2))
            p.drawEllipse(QtCore.QPointF(sp.anchor[0] * S, sp.anchor[1] * S), 6, 6)
            e = sp.anchor_end
            if e is not None:
                p.drawText(QtCore.QPointF(sp.anchor[0] * S + 8, sp.anchor[1] * S - 8),
                           'anchor %s' % (getattr(e, 'frame', None) or getattr(e, 'key', None)
                                          or ('web node' if hasattr(e, 'wrap') else 'fixed'),))
        if sp.grounded:
            p.setPen(QtGui.QColor(255, 255, 0))
            p.drawText(QtCore.QPointF((sp.x - 20) * S, (sp.y + 24) * S), 'on %s' % (sp.ground_id,))

    def draw_pixel_lines(self, p, lines, alpha=0.95):
        """Webs as in the game: 1-game-pixel lines (web_colour white, web_alpha 0.95), drawn at game resolution and
        scaled up with no smoothing, so they are pixelated exactly like the sprites."""
        if not lines:
            return
        S = self.K
        x0 = int(math.floor(min(min(l[0], l[2]) for l in lines))) - 2
        y0 = int(math.floor(min(min(l[1], l[3]) for l in lines))) - 2
        x1 = int(math.ceil(max(max(l[0], l[2]) for l in lines))) + 2
        y1 = int(math.ceil(max(max(l[1], l[3]) for l in lines))) + 2
        w, h = x1 - x0, y1 - y0
        if w <= 0 or h <= 0 or w * h > 4000000:
            return
        img = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        q = QtGui.QPainter(img)
        q.setRenderHint(QtGui.QPainter.Antialiasing, False)
        q.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, int(255 * alpha)), 1))
        for ax, ay, bx, by in lines:
            q.drawLine(int(round(ax)) - x0, int(round(ay)) - y0, int(round(bx)) - x0, int(round(by)) - y0)
        q.end()
        p.save()
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, False)
        p.drawImage(QtCore.QRectF(x0 * S, y0 * S, w * S, h * S), img)
        p.restore()

    def paint_scene(self, p):
        sp, S, k = self.spider, self.K, self.k
        if self.debug_boxes:
            self.paint_debug(p)
        pen = QtGui.QPen(QtGui.QColor(255, 255, 255, int(255 * 0.95)), max(1.0, S * 0.75))   # web_colour / web_alpha
        p.setPen(pen)
        for b in self.world.boards:                    # skateboards: original deck and wheel sprites
            if self.board_spr:
                for lx, ly in SK.WHEELS:
                    ox, oy = SK.rot(lx, ly, b.angle)
                    self.draw(p, self.board_spr[1], 0, b.x + ox, b.y + oy, 1, 1, b.wheel_rot)
                self.draw(p, self.board_spr[0], 0, b.x, b.y, 1, 1, b.angle)
        lines = sp.weaver.draw_segments() + sp.weaver.strand(sp)
        grapple_end = sp.anchor or ((sp.shot['x'], sp.shot['y']) if sp.shot else None)
        if grapple_end:
            gsx, gsy = sp.spinneret()
            lines.append((gsx, gsy, grapple_end[0], grapple_end[1]))
        self.draw_pixel_lines(p, lines)
        for x1, y1, x2, y2, a in sp.weaver.fading_lines():          # cut pieces fade out (oWeb_Draw_0)
            self.draw_pixel_lines(p, [(x1, y1, x2, y2)], 0.95 * a)
        if self.node is not None:
            held = {id(n) for s in sp.weaver.strands if not s.fade for n in (s.a, s.b)}
            for n in sp.weaver.nodes:
                if id(n) in held or n is sp.weaver.a:
                    self.draw(p, self.node, 0, n.x, n.y)
        if self.laser_spr:
            for s in sp.lasers.shots:                                   # sBullet, 1 frame per step, along its path
                self.draw(p, self.laser_spr[0], sp.lasers.sprite_frame(s), s.x, s.y, 1, 1, s.angle)
            for ix, iy, age in sp.lasers.impacts:                       # sBulletImpact at 30 fps
                self.draw(p, self.laser_spr[1], age // 2, ix, iy)
        if self.spark_spr and sp.sparks.items:
            self.draw_sparks(p)
        if self.controls and self.cursor_spr:      # crosshairs: mouse (sCursor) and where a web would land
            if self.cross:
                self.draw(p, self.cursor_spr[1], 0, self.cross[0], self.cross[1], 0.5, 0.5)
            if self.mouse:
                self.draw(p, self.cursor_spr[0], 0, self.mouse[0], self.mouse[1], 0.5, 0.5)
        tilt = sp.draw_tilt()                         # snapped to 5 degrees like the game (L880)
        body = sp.body_points()
        abx, aby, headx, heady = body                 # draw order and offsets RECOVERED
        self.draw(p, k['abdomen'], 1, abx, aby, 1, 1, tilt)
        self.draw(p, k['abdomen'], 0, abx, aby, 1, 1, tilt)
        for leg in sorted(sp.legs, key=lambda l: l.index):     # straight legs (skin 0: bent_legs 0)
            hx, hy = sp.hip(leg, body)
            fx, fy = leg.foot
            d = min(LEGSPAN, math.hypot(fx - hx, fy - hy))
            ang = math.degrees(math.atan2(-(fy - hy), fx - hx))
            self.draw(p, k['leg'], 0, hx, hy, max(d, 2) / 16.0, -1 if leg.side < 0 else 1, ang)
        lean, look = sp.lean()
        r = math.radians(look)                        # the crown lags the head by head_top_move_ratio 0.4 (L956)
        self.draw(p, k['head_top'], 0, headx - 0.4 * lean * math.cos(r), heady + 0.4 * lean * math.sin(r), 1, 1, tilt)
        if math.cos(math.radians(look - tilt - 90)) > 0:                 # looking up (L958-L959)
            self.draw(p, k['head_top'], 0, headx, heady, 1, 1, tilt)
        self.draw(p, k['head'], int(sp.lasers.kick() * 5), headx, heady, 1, 1, tilt)   # eyes glow on a shot (L961)
        for shx, shy, tx, ty, ang, side in sp.palps.arms:                # upper arms, then the tips (L977-L985)
            self.draw(p, k['pedipalp'], 1, shx, shy, math.hypot(tx - shx, ty - shy) / 8.0, side,
                      math.degrees(math.atan2(shy - ty, tx - shx)))
        for shx, shy, tx, ty, ang, side in sp.palps.arms:
            self.draw(p, k['pedipalp'], 0, tx, ty, 1, side, ang)
        if self.controls:                             # small label above the spider instead of a screen-wide HUD
            p.setPen(QtGui.QColor(255, 255, 255, 235))
            f = QtGui.QFont('Segoe UI')
            f.setPixelSize(int(5 * S))
            p.setFont(f)
            rect = QtCore.QRectF((sp.x - 120) * S, (sp.y - LEGSPAN - 30) * S, 240 * S, 14 * S)
            p.fillRect(rect.adjusted(40 * S, 0, -40 * S, 0), QtGui.QColor(0, 0, 0, 120))
            p.drawText(rect, K.AlignCenter, 'A/D walk  Space jump  L grapple  R weave  M/R laser  B board  T trick  Esc')


class _Tee:
    """Writes to the console and to the log file (time-stamped lines)."""
    def __init__(self, stream, log):
        self.stream, self.log, self.bol = stream, log, True

    def write(self, s):
        if self.stream is not None:
            try:
                self.stream.write(s)
            except (OSError, ValueError):
                pass
        try:
            for part in s.splitlines(True):
                if self.bol:
                    self.log.write(time.strftime('%H:%M:%S '))
                self.log.write(part)
                self.bol = part.endswith('\n')
            self.log.flush()
        except (OSError, ValueError):
            pass
        return len(s)

    def flush(self):
        if self.stream is not None:
            try:
                self.stream.flush()
            except (OSError, ValueError):
                pass

    def __getattr__(self, name):
        return getattr(self.stream, name)


def open_log(path=None):
    """Console output and errors also go to a log file (the previous run's file is kept as .1). Holds nothing
    personal: monitor sizes, window counts, error tracebacks."""
    path = path or os.environ.get('DP_LOG') or os.path.join(os.path.expanduser('~'), 'DesktopPlaygroundLocal',
                                                             'logs', 'desktop.log')
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            os.replace(path, path + '.1')
        log = open(path, 'w', encoding='utf-8', buffering=1)
    except OSError:
        return None
    log.write('Desktop Playground log, started %s\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
    sys.stdout = _Tee(sys.stdout, log)
    sys.stderr = _Tee(sys.stderr, log)

    def hook(tp, val, tb):
        import traceback
        print('UNCAUGHT ERROR:', file=sys.stderr)
        traceback.print_exception(tp, val, tb, file=sys.stderr)
    sys.excepthook = hook
    return path


def only_copy():
    """A named mutex, held until the process ends; None when another copy already runs (two would fight over the
    hotkeys and the saved webs)."""
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateMutexW.restype = wintypes.HANDLE
    h = k32.CreateMutexW(None, False, 'Local\\DesktopPlayground')
    if ctypes.get_last_error() == 183:                # ERROR_ALREADY_EXISTS
        k32.CloseHandle(wintypes.HANDLE(h))
        return None
    return h or True


def main(argv=None):
    ap = argparse.ArgumentParser(description='Desktop Playground prototype')
    ap.add_argument('--scale', type=float, help='physical screen pixels per game pixel (default: the saved setting, 3)')
    ap.add_argument('--assets', help='local Webbed extraction (default %s or env DP_ASSETS)' % SP.DEFAULT_ASSETS)
    ap.add_argument('--controls', action='store_true', help='start in control mode')
    ap.add_argument('--vision', action='store_true',
                    help='EXPERIMENTAL: pixel checks and visual rectangles (more CPU)')
    ap.add_argument('--no-uia', action='store_true',
                    help='do not read app / browser-tab elements via UI Automation (window edges only)')
    ap.add_argument('--debug', '--debug-boxes', dest='debug', action='store_true',
                    help='show collision geometry (also Ctrl+Alt+D)')
    ap.add_argument('--mute', action='store_true', help='no sound effects (toggle with Ctrl+Alt+V)')
    a = ap.parse_args(argv)
    if not only_copy():
        print('Desktop Playground is already running (spider icon next to the clock).', flush=True)
        return ALREADY_RUNNING
    saved = ST.Settings()
    scale = a.scale or saved['scale']                 # options win for this run and are not saved
    logpath = open_log()
    if logpath:
        print('log: %s' % logpath, flush=True)
    qapp = QtWidgets.QApplication(sys.argv[:1])
    app = App(qapp, scale, SP.assets_dir(a.assets), a.debug, use_vision=a.vision, use_uia=saved['uia'] and not a.no_uia,
              sound=not (a.mute or saved['mute']), settings=saved)
    app.start()
    if a.controls:
        app.set_controls(True)
    print('Desktop Playground: %d monitor(s), %d windows, scale %.1f. Ctrl+Alt+C control mode, Ctrl+Alt+S summon, '
          'Ctrl+Alt+Q quit.' % (len(app.mons), sum(1 for t in app.tops if not t['tool'] and not t['maximized']),
                                scale), flush=True)
    try:
        return qapp.exec()
    finally:
        app.save_webs()
        app.tray.hide()
        app.stop()
        if app.audio_out is not None:
            app.audio_out.stop()


if __name__ == '__main__':
    sys.exit(main())
