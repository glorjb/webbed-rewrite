"""Double-click to start Desktop Playground without a console window (run run.bat once first: it installs the
packages). Start with Windows runs this file too."""
import ctypes
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
os.chdir(ROOT)


def say(text, icon=0x10):
    ctypes.windll.user32.MessageBoxW(None, text, 'Desktop Playground', icon)


try:
    from desktop.app import main
    code = main()
except ImportError as e:
    say('A required package is missing (%s).\n\nRun run.bat once: it installs what is needed.' % (e.name or e))
    code = 1
except FileNotFoundError as e:
    say('%s\n\nThe README explains how to extract the sprites and sounds from your copy of Webbed.' % e)
    code = 1
except Exception as e:
    say('Desktop Playground stopped with an error:\n%r\n\nThe log is in DesktopPlaygroundLocal\\logs\\desktop.log '
        'in your user folder.' % e)
    raise
if code == 3:                                          # desktop.app.ALREADY_RUNNING
    say('Desktop Playground is already running. Look for the spider icon next to the clock.', 0x40)
sys.exit(code)
