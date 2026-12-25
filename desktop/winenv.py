"""Read-only view of the Windows desktop: monitors and visible top-level application windows, in PHYSICAL pixels
(the process must be per-monitor DPI aware; Qt 6 sets per-monitor v2 before any window exists).

No window is ever modified; only GetWindowRect-style queries (EnumWindows, DwmGetWindowAttribute, GetMonitorInfo).
"""
import ctypes
from ctypes import wintypes

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TRANSPARENT = 0x80, 0x08000000, 0x20
WS_CHILD = 0x40000000
IGNORED_CLASSES = {'Progman', 'WorkerW', 'Shell_TrayWnd', 'Shell_SecondaryTrayWnd', 'Windows.UI.Core.CoreWindow',
                   'NotifyIconOverflowWindow', 'TopLevelWindowForOverflowXamlIsland', 'XamlExplorerHostIslandWindow',
                   'ApplicationManager_ImmersiveShellWindow', 'Shell_InputSwitchTopLevelWindow'}
MIN_SIZE = 60          # physical px; smaller windows (tooltips, popups) are ignored

user32.GetWindowLongW.restype = ctypes.c_long
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
MonitorEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                     wintypes.LPARAM)


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT),
                ('dwFlags', wintypes.DWORD), ('szDevice', wintypes.WCHAR * 32)]


def _rect(r):
    return (r.left, r.top, r.right, r.bottom)


def monitors():
    """[{'device', 'rect', 'work', 'primary'}] in physical pixels."""
    out = []

    def cb(hmon, hdc, lprc, lp):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            out.append({'device': mi.szDevice, 'rect': _rect(mi.rcMonitor), 'work': _rect(mi.rcWork),
                        'primary': bool(mi.dwFlags & 1)})
        return True
    user32.EnumDisplayMonitors(None, None, MonitorEnumProc(cb), 0)
    return out


def _frame(hwnd):
    r = wintypes.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) == 0:
        return _rect(r)
    if user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return _rect(r)
    return None


def _cloaked(hwnd):
    v = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v))
    return v.value != 0


def _class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def windows(exclude=(), mons=None):
    """Visible application windows in z-order (topmost first): [{'hwnd', 'rect', 'title', 'class'}], physical px.
    Skips: invisible, minimised, maximised, cloaked (other virtual desktops, suspended UWP), tool windows,
    shell/desktop windows, tiny windows, windows covering a whole monitor work area (fullscreen apps), and every
    window below a maximised / fullscreen window on the same monitor (hidden from view)."""
    mons = mons if mons is not None else monitors()
    works = [m['work'] for m in mons]
    covered = []          # work areas hidden by a maximised / fullscreen window higher in the z-order
    out = []

    def on_covered(r):
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        return any(w[0] <= cx <= w[2] and w[1] <= cy <= w[3] for w in covered)

    def cb(hwnd, lp):
        h = int(hwnd or 0)
        if h in exclude or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        st = user32.GetWindowLongW(hwnd, GWL_STYLE)
        if ex & (WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT) or st & WS_CHILD:
            return True
        cls = _class(hwnd)
        if cls in IGNORED_CLASSES or _cloaked(hwnd):
            return True
        r = _frame(hwnd)
        if not r or r[2] - r[0] < MIN_SIZE or r[3] - r[1] < MIN_SIZE or on_covered(r):
            return True
        full = [w for w in works if r[0] <= w[0] and r[1] <= w[1] and r[2] >= w[2] and r[3] >= w[3]]
        if user32.IsZoomed(hwnd) or full:
            # background-like: not a platform, and everything below it on that monitor is hidden
            cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
            covered.extend(full or [w for w in works if w[0] <= cx <= w[2] and w[1] <= cy <= w[3]])
            return True
        out.append({'hwnd': h, 'rect': r, 'title': _title(hwnd), 'class': cls})
        return True
    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return out


def fullscreen_on(r, mons, zoomed):
    """Indices of the monitors a window rectangle fills completely, taskbar area included: a fullscreen game, video
    or presentation. With an auto-hiding taskbar (work area == monitor) a maximised window fills the monitor too,
    so there only a window that is not maximised counts."""
    out = []
    for i, m in enumerate(mons):
        mr, wk = m['rect'], m['work']
        if r[0] <= mr[0] and r[1] <= mr[1] and r[2] >= mr[2] and r[3] >= mr[3] and (wk != mr or not zoomed):
            out.append(i)
    return out


def toplevels(exclude=(), mons=None):
    """Every visible top-level window that is not hidden behind a maximised / fullscreen one, in z-order (topmost
    first): [{'hwnd', 'rect', 'class', 'maximized', 'tool', 'fullscreen'}] (physical px; 'fullscreen' lists the
    indices in `mons` of the monitors the window fills). Used for occlusion and browser viewports."""
    mons = mons if mons is not None else monitors()
    works = [m['work'] for m in mons]
    covered, out = [], []

    def cb(hwnd, lp):
        h = int(hwnd or 0)
        if h in exclude or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TRANSPARENT or user32.GetWindowLongW(hwnd, GWL_STYLE) & WS_CHILD:
            return True
        cls = _class(hwnd)
        if cls in IGNORED_CLASSES or _cloaked(hwnd):
            return True
        r = _frame(hwnd)
        if not r or r[2] - r[0] < MIN_SIZE or r[3] - r[1] < MIN_SIZE:
            return True
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        if any(w[0] <= cx <= w[2] and w[1] <= cy <= w[3] for w in covered):
            return True
        full = [w for w in works if r[0] <= w[0] and r[1] <= w[1] and r[2] >= w[2] and r[3] >= w[3]]
        is_zoomed = bool(user32.IsZoomed(hwnd))
        zoomed = is_zoomed or bool(full)
        tool = bool(ex & WS_EX_TOOLWINDOW)
        fs = [] if tool else fullscreen_on(r, mons, is_zoomed)
        out.append({'hwnd': h, 'rect': r, 'class': cls, 'maximized': zoomed, 'tool': tool, 'fullscreen': fs})
        if zoomed:
            covered.extend(full or [w for w in works if w[0] <= cx <= w[2] and w[1] <= cy <= w[3]])
        return True
    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return out


def browser_viewports(tops):
    """Chromium page areas: [{'top': top-level hwnd, 'z': index in `tops`, 'rect': physical client rect of the
    Chrome_RenderWidgetHostHWND child}]. Works for Chrome, Edge, Opera, Brave (all Chromium)."""
    out = []
    for z, t in enumerate(tops):
        if t['class'] != 'Chrome_WidgetWin_1':
            continue
        found = []

        def cb(hwnd, lp):
            if _class(hwnd) == 'Chrome_RenderWidgetHostHWND' and user32.IsWindowVisible(hwnd):
                r = wintypes.RECT()
                if user32.GetWindowRect(hwnd, ctypes.byref(r)) and r.right - r.left > 50 and r.bottom - r.top > 50:
                    found.append(_rect(r))
            return True
        user32.EnumChildWindows(t['hwnd'], EnumWindowsProc(cb), 0)
        for r in found:
            out.append({'top': t['hwnd'], 'z': z, 'rect': r})
    return out


def client_rect(hwnd):
    """Client area in physical screen px (per-monitor DPI aware process)."""
    r = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(r)):
        return None
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return (pt.x, pt.y, pt.x + r.right, pt.y + r.bottom)


SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_ASYNCWINDOWPOS = 0x1, 0x4, 0x10, 0x4000


def window_token(hwnd):
    """'pid:creation time' of the window's process, or None when the window is gone. With the handle it names one
    window for as long as it lives (handles and process ids alone are reused)."""
    pid = wintypes.DWORD()
    if not user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid)):
        return None
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000, False, pid.value)              # PROCESS_QUERY_LIMITED_INFORMATION
    made = 0
    if h:
        t = [wintypes.FILETIME() for _ in range(4)]
        if k32.GetProcessTimes(wintypes.HANDLE(h), *[ctypes.byref(v) for v in t]):
            made = t[0].dwHighDateTime << 32 | t[0].dwLowDateTime
        k32.CloseHandle(wintypes.HANDLE(h))
    return '%d:%d' % (pid.value, made)


def move_window(hwnd, x, y):
    """Move a top-level window (physical px) without resizing, activating it or changing its z-order. The frame
    rectangle used here is the DWM one; the window rectangle may include invisible resize borders, so the move is
    applied as a delta."""
    cur = _frame(hwnd)
    r = wintypes.RECT()
    if not cur or not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    dx, dy = x - cur[0], y - cur[1]
    return bool(user32.SetWindowPos(hwnd, None, r.left + dx, r.top + dy, 0, 0,
                                    SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS))


def foreground():
    return int(user32.GetForegroundWindow() or 0)


if __name__ == '__main__':
    # per-monitor v2, like Qt, so the numbers match what the app sees
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    for mo in monitors():
        print('monitor', mo)
    for w in windows():
        print('window', w['rect'], w['class'], repr(w['title'][:60]))
    tops = toplevels()
    for v in browser_viewports(tops):
        print('browser viewport', v['rect'], 'z', v['z'], 'maximized', tops[v['z']]['maximized'])
