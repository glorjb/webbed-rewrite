"""The notification-area icon with its menu, and the settings window. Changes apply at once and are saved."""
from PySide6 import QtCore, QtGui, QtWidgets

from desktop import settings as ST


class SettingsWindow(QtWidgets.QDialog):
    def __init__(self, app):
        super().__init__(None, QtCore.Qt.Window | QtCore.Qt.WindowTitleHint | QtCore.Qt.WindowCloseButtonHint)
        self.app = app
        self.setWindowTitle('Desktop Playground settings')
        self.setWindowIcon(app.icon())
        form = QtWidgets.QFormLayout(self)
        form.setContentsMargins(20, 18, 20, 18)
        form.setVerticalSpacing(12)
        form.setHorizontalSpacing(18)

        self.scale, scale_row = self.slider(int(ST.SCALE_MIN * 2), int(ST.SCALE_MAX * 2), 1, lambda v: '%gx' % (v / 2))
        self.scale.valueChanged.connect(lambda v: app.change('scale', v / 2))
        form.addRow('&Size', scale_row)
        form.labelForField(scale_row).setBuddy(self.scale)

        self.sound = QtWidgets.QCheckBox('&Play sound effects')
        self.sound.toggled.connect(lambda on: app.change('mute', not on))
        form.addRow('Sound', self.sound)
        self.volume, vol_row = self.slider(0, 100, 10, lambda v: '%d%%' % v)
        self.volume.valueChanged.connect(lambda v: app.change('volume', v / 100))
        form.addRow('&Volume', vol_row)
        form.labelForField(vol_row).setBuddy(self.volume)

        self.uia = QtWidgets.QCheckBox('Stand on things &inside apps and web pages')
        self.uia.toggled.connect(lambda on: app.change('uia', on))
        form.addRow('Desktop', self.uia)
        form.addRow('', self.note('Turn off to use window edges only. This lowers CPU use.'))
        self.keep = QtWidgets.QCheckBox('&Keep webs after closing')
        self.keep.toggled.connect(lambda on: app.change('keep_webs', on))
        form.addRow('', self.keep)

        self.auto = QtWidgets.QCheckBox('Start when I sign in to &Windows')
        self.auto.toggled.connect(self.set_autostart)
        form.addRow('Startup', self.auto)
        self.layout().setSizeConstraint(QtWidgets.QLayout.SetFixedSize)

    @staticmethod
    def slider(lo, hi, page, text):
        s = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        s.setRange(lo, hi)
        s.setPageStep(page)
        s.setMinimumWidth(220)
        val = QtWidgets.QLabel(text(hi))
        val.setMinimumWidth(val.fontMetrics().horizontalAdvance('100%') + 4)
        val.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        s.valueChanged.connect(lambda v: val.setText(text(v)))
        row = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(s, 1)
        h.addWidget(val)
        return s, row

    @staticmethod
    def note(text):
        lab = QtWidgets.QLabel(text)
        lab.setEnabled(False)
        return lab

    def sync(self):
        """Show the current state (hotkeys and command-line options change it too) without triggering changes."""
        a = self.app
        for w, v in ((self.scale, round(a.K * 2)), (self.volume, round(a.mixer.master * 100))):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)
        self.scale.parentWidget().findChild(QtWidgets.QLabel).setText('%gx' % a.K)
        self.volume.parentWidget().findChild(QtWidgets.QLabel).setText('%d%%' % self.volume.value())
        for w, on in ((self.sound, not a.sfx.muted), (self.uia, a.use_uia), (self.keep, a.settings['keep_webs']),
                      (self.auto, ST.autostart_enabled())):
            w.blockSignals(True)
            w.setChecked(on)
            w.blockSignals(False)
        self.volume.setEnabled(not a.sfx.muted)

    def set_autostart(self, on):
        if ST.set_autostart(on) != on:
            QtWidgets.QMessageBox.warning(self, self.windowTitle(),
                                          'Windows did not accept the change. The log file has the reason.')
            self.sync()


class Tray:
    def __init__(self, app):
        self.app = app
        self.window = None
        self.icon = QtWidgets.QSystemTrayIcon(app.icon(), app.qapp)
        self.icon.setToolTip('Desktop Playground')
        m = self.menu = QtWidgets.QMenu()
        m.addAction('Control the spider\tCtrl+Alt+C', lambda: QtCore.QTimer.singleShot(150, self.control))
        m.addAction('Bring the spider back', app.respawn)
        m.addAction('Clear all webs', app.clear_webs)
        m.addSeparator()
        self.sound = m.addAction('Sound\tCtrl+Alt+V')
        self.sound.setCheckable(True)
        self.sound.triggered.connect(lambda on: app.change('mute', not on))
        m.addAction('Settings...', self.open_settings)
        m.addSeparator()
        m.addAction('Quit\tCtrl+Alt+Q', lambda: app.hotkey('quit'))
        m.aboutToShow.connect(self.sync)
        self.icon.setContextMenu(m)
        self.icon.activated.connect(self.activated)
        self.icon.show()

    def control(self):
        if not self.app.controls:
            self.app.set_controls(True)

    def activated(self, reason):
        if reason == QtWidgets.QSystemTrayIcon.Trigger:
            self.open_settings()

    def open_settings(self):
        if self.window is None:
            self.window = SettingsWindow(self.app)
        self.window.sync()
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def sync(self):
        self.sound.setChecked(not self.app.sfx.muted)
        if self.window is not None and self.window.isVisible():
            self.window.sync()

    def own_windows(self):
        """Window handles of the settings window: a floor like any other window, but never scanned for elements
        (UI Automation must not query a window of its own process)."""
        w = self.window
        return {int(w.winId())} if w is not None and w.isVisible() else set()

    def hide(self):
        self.icon.hide()
        if self.window is not None:
            self.window.close()
