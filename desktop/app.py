"""Desktop Playground prototype: the original spider on the Windows desktop.

    python -m desktop [--scale 2] [--assets <local extraction>] [--screen 0]

Transparent, frameless, always-on-top overlay over the primary screen's work area. Global hotkeys (polled with
GetAsyncKeyState, no hooks):
    Ctrl+Alt+C   toggle CONTROLS: on = the overlay takes mouse and keyboard (A/D or arrows walk, Space/W jump, hold the
                 left mouse button to shoot a grapple at the cursor, R resets the spider); off = click-through, the
                 spider idles and the desktop works normally
    Ctrl+Alt+Q   quit (always works); Esc also quits while controls are on
"""
import argparse
import ctypes
import math
import os
import sys
import time

from PySide6 import QtCore, QtGui, QtWidgets

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from desktop import sprites as SP          # noqa: E402
from desktop.spider import Spider, World, Input, LEGSPAN   # noqa: E402

user32 = ctypes.windll.user32
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT, WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x20, 0x80000, 0x80, 0x08000000
VK = {'ctrl': 0x11, 'alt': 0x12, 'C': 0x43, 'Q': 0x51, 'A': 0x41, 'D': 0x44, 'W': 0x57, 'R': 0x52,
      'left': 0x25, 'right': 0x27, 'up': 0x26, 'space': 0x20, 'esc': 0x1B, 'lmb': 0x01}

user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.restype = ctypes.c_long


def down(name):
    return bool(user32.GetAsyncKeyState(VK[name]) & 0x8000)


class Overlay(QtWidgets.QWidget):
    def __init__(self, screen, scale, assets):
        super().__init__(None, QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint | QtCore.Qt.Tool)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        geo = screen.availableGeometry()
        self.setGeometry(geo)
        self.S = float(scale)
        self.world = World(geo.width() / self.S, geo.height() / self.S)
        self.spider = Spider(self.world)
        names = list(SP.SKIN0.values())
        self.spr = SP.load_sprites(assets, names, QtGui.QPixmap)
        self.k = {key: self.spr[n] for key, n in SP.SKIN0.items()}
        self.controls = False
        self.prev_keys = {}
        self.jump_latch = False
        self.dirty = QtCore.QRect()
        self.last_t = time.perf_counter()
        self.acc = 0.0
        self.fps_frames, self.fps_t, self.fps = 0, time.perf_counter(), 0.0
        self.timer = QtCore.QTimer(self)
        self.timer.setTimerType(QtCore.Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(8)

    # ------------------------------------------------------------------ window styles
    def showEvent(self, e):
        super().showEvent(e)
        self.set_click_through(True)

    def set_click_through(self, on):
        hwnd = int(self.winId())
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex |= WS_EX_LAYERED | WS_EX_TOOLWINDOW
        if on:
            ex |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        else:
            ex &= ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)

    def set_controls(self, on):
        self.controls = on
        self.set_click_through(not on)
        if on:
            self.raise_()
            self.activateWindow()
            user32.SetForegroundWindow(int(self.winId()))
        self.update()                               # full repaint: catch-all background + HUD
        print('controls', 'ON' if on else 'OFF (click-through)', flush=True)

    # ------------------------------------------------------------------ loop
    def edge(self, name):
        now = down(name)
        was = self.prev_keys.get(name, False)
        self.prev_keys[name] = now
        return now and not was

    def tick(self):
        ctrl_alt = down('ctrl') and down('alt')
        if (ctrl_alt and self.edge('Q')) or (self.controls and self.edge('esc')):
            print('quit', flush=True)
            QtWidgets.QApplication.quit()
            return
        if ctrl_alt and self.edge('C'):
            self.set_controls(not self.controls)
        now = time.perf_counter()
        self.acc = min(self.acc + now - self.last_t, 0.1)
        self.last_t = now
        inp = Input()
        cur = QtGui.QCursor.pos() - self.geometry().topLeft()
        inp.aim = (cur.x() / self.S, cur.y() / self.S)
        if self.controls and not ctrl_alt:
            inp.hm = (down('D') or down('right')) - (down('A') or down('left'))
            j = down('space') or down('W') or down('up')
            inp.jump_pressed = j and not self.jump_latch
            self.jump_latch = j
            inp.grapple = down('lmb') and self.underMouse_or_inside(cur)
            if self.edge('R'):
                self.spider = Spider(self.world)
        stepped = False
        while self.acc >= 1 / 60:
            self.spider.step(inp)
            inp.jump_pressed = False
            self.acc -= 1 / 60
            stepped = True
        if stepped:
            r = self.scene_rect()
            self.update(r.united(self.dirty))
            self.dirty = r
            self.fps_frames += 1
            if now - self.fps_t >= 1:
                self.fps = self.fps_frames / (now - self.fps_t)
                self.fps_frames, self.fps_t = 0, now

    def underMouse_or_inside(self, cur):
        return 0 <= cur.x() < self.width() and 0 <= cur.y() < self.height()

    def scene_rect(self):
        sp, S = self.spider, self.S
        pad = LEGSPAN + 24
        r = QtCore.QRectF((sp.x - pad) * S, (sp.y - pad) * S, 2 * pad * S, 2 * pad * S)
        for pt in ((sp.shot['x'], sp.shot['y']) if sp.shot else None, sp.anchor):
            if pt:
                r = r.united(QtCore.QRectF(min(sp.x, pt[0]) * S - 8, min(sp.y, pt[1]) * S - 8,
                                           abs(pt[0] - sp.x) * S + 16, abs(pt[1] - sp.y) * S + 16))
        if self.controls:
            r = r.united(QtCore.QRectF(0, 0, 640, 60))
        return r.toAlignedRect()

    # ------------------------------------------------------------------ drawing
    def draw(self, p, spr, frame, x, y, xs=1.0, ys=1.0, angle=0.0, alpha=1.0):
        """draw_sprite_ext in game coordinates (GML angles: counter-clockwise, y down)."""
        S = self.S
        p.save()
        p.setOpacity(alpha)
        p.translate(x * S, y * S)
        p.rotate(-angle)
        p.scale(xs * S, ys * S)
        p.drawPixmap(QtCore.QPointF(-spr.ox, -spr.oy), spr.frames[frame % len(spr.frames)])
        p.restore()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
        # controls on: an (almost) invisible fill so the overlay receives clicks everywhere
        p.fillRect(e.rect(), QtGui.QColor(0, 0, 0, 1 if self.controls else 0))
        p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, False)
        sp, S, k = self.spider, self.S, self.k
        # web line (web_colour white, web_alpha 0.95: RECOVERED); width APPROX
        end = sp.anchor or ((sp.shot['x'], sp.shot['y']) if sp.shot else None)
        if end:
            sx, sy = sp.spinneret()
            pen = QtGui.QPen(QtGui.QColor(255, 255, 255, int(255 * 0.95)), max(1.0, S))
            p.setPen(pen)
            p.drawLine(QtCore.QPointF(sx * S, sy * S), QtCore.QPointF(end[0] * S, end[1] * S))
        tilt = sp.tilt
        c, s = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))

        def rot(dx, dy):           # body-local offset rotated by tilt (GML: y down, ccw)
            return sp.x + dx * c + dy * s, sp.y - dx * s + dy * c

        # abdomen behind the head (draw order RECOVERED; offsets APPROX)
        abx, aby = rot(-sp.facing * 3, -6)
        self.draw(p, k['abdomen'], 1, abx, aby, 1, 1, tilt)
        self.draw(p, k['abdomen'], 0, abx, aby, 1, 1, tilt)
        # legs: straight single segment for skin 0 (bent_legs 0), leg sprite 16 px long from its origin
        for leg in sorted(sp.legs, key=lambda l: -l.rank):
            hx, hy = sp.hip(leg)
            fx, fy = leg.foot
            d = min(LEGSPAN, math.hypot(fx - hx, fy - hy))
            ang = math.degrees(math.atan2(-(fy - hy), fx - hx))
            self.draw(p, k['leg'], 0, hx, hy, max(d, 2) / 16.0, -leg.side if leg.side < 0 else 1, ang)
        # head, eyes glow while shooting (head_shoot frames 1-3: RECOVERED sprite set; timing APPROX)
        hx, hy = rot(sp.facing * 1.5, -5)
        frame = 0 if sp.shoot_anim <= 0 else 1 + (3 - min(3, sp.shoot_anim * 3 // 10))
        self.draw(p, k['head'], frame, hx, hy, 1, 1, tilt)
        # head_top (moves with the aim, head_top_move_ratio) is not drawn yet: its condition in draw_spider is not
        # decoded and drawing it always covers the eyes (PLACEHOLDER)
        # pedipalps, mirrored (RECOVERED); reach animation APPROX
        reach = 0.5 + 0.5 * math.sin(sp.walk_phase) if sp.grounded and abs(sp.vx) > 5 else 0.0
        for side in (-1, 1):
            px, py = rot(side * 3, 6 + reach)
            self.draw(p, k['pedipalp'], 0, px, py, 1, side, -90 - side * 15 + tilt)
        if self.controls:
            p.setPen(QtGui.QColor(255, 255, 255, 230))
            p.setFont(QtGui.QFont('Segoe UI', 10))
            p.fillRect(QtCore.QRect(8, 8, 620, 44), QtGui.QColor(0, 0, 0, 140))
            p.drawText(QtCore.QRect(16, 10, 610, 40), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                       'CONTROLS ON  -  A/D walk, Space jump, hold left mouse = grapple, R reset\n'
                       'Ctrl+Alt+C: click-through   Ctrl+Alt+Q / Esc: quit      %s  %.0f fps'
                       % (sp.state(), self.fps))
        p.end()


def main(argv=None):
    ap = argparse.ArgumentParser(description='Desktop Playground prototype')
    ap.add_argument('--scale', type=float, default=2.0, help='screen pixels per game pixel (logical)')
    ap.add_argument('--assets', help='local Webbed extraction (default %s or env DP_ASSETS)' % SP.DEFAULT_ASSETS)
    ap.add_argument('--screen', type=int, default=None, help='screen index (default: primary)')
    ap.add_argument('--controls', action='store_true', help='start with controls on')
    a = ap.parse_args(argv)
    app = QtWidgets.QApplication(sys.argv[:1])
    screen = app.screens()[a.screen] if a.screen is not None else app.primaryScreen()
    w = Overlay(screen, a.scale, SP.assets_dir(a.assets))
    w.show()
    if a.controls:
        w.set_controls(True)
    print('Desktop Playground running on %s (%dx%d, scale %.1f). Ctrl+Alt+C controls, Ctrl+Alt+Q quit.'
          % (screen.name(), w.width(), w.height(), a.scale), flush=True)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
