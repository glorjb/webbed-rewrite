"""Saved settings and the start-with-Windows switch.

Everything the app writes lives outside the repository, in %USERPROFILE%\\DesktopPlaygroundLocal (env DP_LOCAL moves
it). Command-line options win over the saved settings for that run and are never written back.
"""
import json
import math
import os
import sys

DEFAULTS = {'scale': 3.0, 'volume': 1.0, 'mute': False, 'uia': True, 'keep_webs': True}
SCALE_MIN, SCALE_MAX = 1.0, 6.0
RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
RUN_NAME = 'DesktopPlayground'


def local_dir():
    return os.environ.get('DP_LOCAL') or os.path.join(os.path.expanduser('~'), 'DesktopPlaygroundLocal')


def write_json(path, data):
    """Write through a temporary file, so a crash or power cut never leaves half a file. True when written."""
    tmp = path + '.tmp'
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(tmp, path)
        return True
    except OSError as e:
        print('could not write %s: %s' % (path, e), flush=True)
        return False


def read_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        print('ignoring unreadable %s: %s' % (path, e), flush=True)
        return None


def clean(name, value):
    """The value if it is usable for this setting, else the default."""
    d = DEFAULTS[name]
    if isinstance(d, bool):
        return value if isinstance(value, bool) else d
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return d
    lo, hi = (SCALE_MIN, SCALE_MAX) if name == 'scale' else (0.0, 1.0)
    return min(max(float(value), lo), hi)


class Settings:
    def __init__(self, path=None):
        self.path = path or os.path.join(local_dir(), 'settings.json')
        got = read_json(self.path)
        got = got if isinstance(got, dict) else {}
        self.values = {k: clean(k, got.get(k, d)) for k, d in DEFAULTS.items()}

    def __getitem__(self, name):
        return self.values[name]

    def set(self, name, value):
        value = clean(name, value)
        if value != self.values[name]:
            self.values[name] = value
            write_json(self.path, self.values)


# ---------------------------------------------------------------------- start with Windows
def launch_command():
    """pythonw runs start.pyw without a console window."""
    exe = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return '"%s" "%s"' % (exe if os.path.exists(exe) else sys.executable, os.path.join(root, 'start.pyw'))


def autostart_enabled(key=RUN_KEY):
    """True when Windows starts this copy of the app at sign-in (a moved folder counts as off)."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, RUN_NAME)[0] == launch_command()
    except OSError:
        return False


def set_autostart(on, key=RUN_KEY):
    """Add or remove this user's sign-in entry (HKCU, no admin rights). Returns the resulting state."""
    import winreg
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, launch_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
    except OSError as e:
        print('could not change start with Windows: %s' % e, flush=True)
    return autostart_enabled(key)
