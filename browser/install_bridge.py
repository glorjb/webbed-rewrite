"""Register (or remove) the Desktop Playground native-messaging host for the current Windows user.

    python browser/install_bridge.py            # register for Chrome (also used by Opera), Edge, Brave
    python browser/install_bridge.py --remove   # undo

Writes browser/host/dp_bridge_host.bat (starts the host with this Python) and
browser/host/com.desktopplayground.bridge.json (the host manifest; only the bridge extension may connect), and
sets HKCU\\Software\\<browser>\\NativeMessagingHosts\\com.desktopplayground.bridge to that manifest's path.
User-level registry only (no admin rights); nothing else is changed.
"""
import argparse
import json
import os
import sys
import winreg

HOST_NAME = 'com.desktopplayground.bridge'
EXTENSION_ID = 'ghhceengokpicoljheddjnjabfpenppd'      # pinned by the "key" in browser/extension/manifest.json
BROWSER_KEYS = {
    'Chrome / Opera': r'Software\Google\Chrome\NativeMessagingHosts',
    'Edge': r'Software\Microsoft\Edge\NativeMessagingHosts',
    'Brave': r'Software\BraveSoftware\Brave-Browser\NativeMessagingHosts',
    'Opera (own key)': r'Software\Opera Software\NativeMessagingHosts',
    'Chromium': r'Software\Chromium\NativeMessagingHosts',
}
HERE = os.path.dirname(os.path.abspath(__file__))
HOST_DIR = os.path.join(HERE, 'host')


def install():
    bat = os.path.join(HOST_DIR, 'dp_bridge_host.bat')
    with open(bat, 'w') as f:
        f.write('@echo off\r\n"%s" -u "%%~dp0dp_bridge_host.py"\r\n' % sys.executable)
    manifest = os.path.join(HOST_DIR, HOST_NAME + '.json')
    with open(manifest, 'w') as f:
        json.dump({'name': HOST_NAME, 'description': 'Desktop Playground geometry bridge (local only)',
                   'path': 'dp_bridge_host.bat', 'type': 'stdio',
                   'allowed_origins': ['chrome-extension://%s/' % EXTENSION_ID]}, f, indent=2)
    for name, base in BROWSER_KEYS.items():
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base + '\\' + HOST_NAME) as k:
            winreg.SetValueEx(k, '', 0, winreg.REG_SZ, manifest)
        print('registered for %s: HKCU\\%s\\%s' % (name, base, HOST_NAME))
    print('host manifest: %s\nhost launcher: %s (Python %s)' % (manifest, bat, sys.executable))


def remove():
    for name, base in BROWSER_KEYS.items():
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, base + '\\' + HOST_NAME)
            print('removed for %s' % name)
        except FileNotFoundError:
            pass


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--remove', action='store_true')
    remove() if ap.parse_args().remove else install()
