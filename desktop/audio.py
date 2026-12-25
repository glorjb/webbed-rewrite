"""Game sound effects: a small software mixer fed to a Qt audio sink, plus the recovered SFX rules.

Sounds are read at runtime from the local Webbed extraction (audio/*.wav + sounds.json); nothing is bundled.

Recovered rules (docs/P1_REVERSE_ENGINEERING.md sections 7-8):
  * footsteps: a lifted foot that lands plays array_random(footsteps) = aLittleFeetSoft_01..08 if footstep_timer <= 0,
    then footstep_timer = footstep_delay (4 frames); gain clamp(speed, 0.15, 1) (draw_spider L775-L802).
  * web shot: webshot_timer = webshot_delay; unless web_sound is still playing, web_sound =
    audio_play_sound_on(audio_em, choose(aThwip2, aThwip3)) at pitch random_range(0.9, 1.1) (oPlayer_Step_0 L192-L196).
  * web snap: aTwangSnap at pitch clamp(1 / (max(len, 1) / 75), 0.01, 100) (snap_web / split_web).
  * laser eyes: aLaserEyes at pitch random_range(0.95, 1.05) (oPlayer_Step_0 L1457-L1458); a laser cut is split_web,
    so it plays aTwangSnap at the cut point with the pitch from the strand's rest length.
  * impact: dv = |v_prev| - |v| in px/frame; |dv| > 1 plays array_random(material-pair set); for the player the gain is
    clamp((|dv| - 4) / 10, 0, 1) (check_impact L17-L20).
The game never sets an audio falloff model, so GameMaker's default (no distance attenuation) applies: only the
asset volume and the gains above shape loudness. Stereo placement relative to the spider is an APPROXIMATION of the
runner's 3D panning (listener at the player, z = -32).
"""
import json
import os
import random
import wave

import numpy as np

import webbed_model as m

from desktop.particles import METAL, material

RATE = 44100
FOOTSTEPS = ['aLittleFeetSoft_0%d' % i for i in range(1, 9)]
WEB_SHOT = ['aThwip2', 'aThwip3']              # choose(151, 152) at oPlayer_Step_0 L195 (asm 0xa7e4b0)
WEB_SNAP = 'aTwangSnap'
PLUCK = 'aTwang'                               # sound 60: a web's note (oWeb_Step_0 L82-L114)
LASER = 'aLaserEyes'                           # sound 147 (oPlayer_Step_0 L1457), pitch random_range(0.95, 1.05)
IMPACT_DEFAULT = ['aDirtImpact_0%d' % i for i in range(1, 7)]   # default cell of the grid: the spider against metal
IMPACT_SOFT = ['aSoftImpacts_0%d' % i for i in range(1, 5)]     # cell [2, 4]: the spider against ordinary ground
FOOTSTEP_DELAY = 4
LISTENER_Z = 32.0                              # audio_listener_position(x, y, -32)


def read_wav(path):
    """Mono float32 samples in -1..1 and the file's sample rate (8/16-bit PCM; stereo is averaged)."""
    with wave.open(path, 'rb') as w:
        ch, width, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if width == 2:
        a = np.frombuffer(raw, '<i2').astype(np.float32) / 32768.0
    elif width == 1:
        a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError('unsupported sample width %d in %s' % (width, path))
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, rate


class Voice:
    __slots__ = ('data', 'pos', 'step', 'gl', 'gr', 'name', 'gain', 'pitch', 'pan', 'vol', 'rate_k', 'release')

    def __init__(self, name, data, rate_k, vol, gain, pitch, pan):
        self.name, self.data, self.pos, self.rate_k, self.vol = name, data, 0.0, rate_k, vol
        self.release = None          # [samples left, total] while fading out
        self.set(gain, pitch, pan)

    def set(self, gain=None, pitch=None, pan=None):
        """audio_sound_gain / audio_sound_pitch on a playing sound."""
        if gain is not None:
            self.gain = gain
        if pitch is not None:
            self.pitch = max(pitch, 1e-3)
        if pan is not None:
            self.pan = max(-1.0, min(1.0, pan))
        g = self.gain * self.vol
        self.step = self.pitch * self.rate_k
        self.gl, self.gr = g * min(1.0, 1.0 - self.pan), g * min(1.0, 1.0 + self.pan)


class Mixer:
    """Pitch by resampling (linear interpolation), per-voice gain and pan, hard-limited float mix."""

    def __init__(self, rate=RATE, max_voices=24):
        self.rate = rate
        self.max_voices = max_voices
        self.sounds = {}          # name -> (samples, source rate, asset volume)
        self.voices = []
        self.master = 1.0

    def add(self, name, data, rate=RATE, volume=1.0):
        self.sounds[name] = (np.asarray(data, np.float32), rate, float(volume))

    def play(self, name, gain=1.0, pitch=1.0, pan=0.0):
        snd = self.sounds.get(name)
        if snd is None or gain <= 0:
            return None
        data, rate, vol = snd
        v = Voice(name, data, rate / self.rate, vol, gain, pitch, pan)
        if len(self.voices) >= self.max_voices:
            self.voices.pop(0)    # the oldest voice gives way
        self.voices.append(v)
        return v

    def playing(self, voice):
        return voice is not None and voice in self.voices

    def fade_out(self, voice, ms):
        """audio_sound_gain(voice, 0, ms): a linear fade, then the voice stops."""
        if self.playing(voice):
            n = max(1, int(self.rate * ms / 1000.0))
            voice.release = [n, n]

    def render(self, n):
        """n stereo frames as a float32 (n, 2) array."""
        out = np.zeros((n, 2), np.float32)
        keep = []
        for v in self.voices:
            idx = v.pos + v.step * np.arange(n, dtype=np.float64)
            last = len(v.data) - 1
            m = int(np.searchsorted(idx, last))           # samples this voice still has
            if m > 0:
                i = idx[:m]
                i0 = i.astype(np.int64)
                f = (i - i0).astype(np.float32)
                s = v.data[i0] * (1 - f) + v.data[np.minimum(i0 + 1, last)] * f
                if v.release is not None:
                    left, total = v.release
                    env = np.clip((left - np.arange(m)) / total, 0.0, 1.0).astype(np.float32)
                    s = s * env
                    v.release[0] = left - n
                out[:m, 0] += s * v.gl
                out[:m, 1] += s * v.gr
            v.pos += v.step * n
            if v.pos < last and (v.release is None or v.release[0] > 0):
                keep.append(v)
        self.voices = keep
        out *= self.master
        np.clip(out, -1.0, 1.0, out=out)
        return out

    def render_bytes(self, n):
        return (self.render(n) * 32767.0).astype('<i2').tobytes()


def load_sounds(mixer, assets, names):
    """Load the named sounds (sounds.json gives each asset's file and volume). Returns the names that loaded."""
    meta = {}
    try:
        with open(os.path.join(assets, 'sounds.json'), encoding='utf-8') as f:
            meta = {s['name']: s for s in json.load(f) if s.get('name')}
    except (OSError, ValueError):
        pass
    got = []
    for name in names:
        s = meta.get(name, {})
        path = os.path.join(assets, 'audio', s.get('file') or name + '.wav')
        try:
            data, rate = read_wav(path)
        except (OSError, EOFError, ValueError, wave.Error):
            continue
        mixer.add(name, data, rate, s.get('volume', 1.0) or 1.0)
        got.append(name)
    return got


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def pan_for(x, y, lx, ly):
    """APPROX: left/right placement of a sound at (x, y) heard by a listener at (lx, ly, -32)."""
    dx = x - lx
    return dx / max(1.0, (dx * dx + (y - ly) ** 2 + LISTENER_Z ** 2) ** 0.5)


class Sfx:
    """Turns spider and web events into sounds, one physics step at a time."""

    def __init__(self, mixer, rng=None):
        self.mixer = mixer
        self.rng = rng or random.Random()
        self.footstep_timer = 0
        self.web_sound = None
        self.muted = False

    def play(self, name, gain=1.0, pitch=1.0, at=None, listener=None):
        if self.muted:
            return None
        pan = pan_for(at[0], at[1], listener[0], listener[1]) if at and listener else 0.0
        return self.mixer.play(name, gain, pitch, pan)

    def step(self, sp, events=()):
        """Call once per 60 Hz step after sp.step(); events are the weaver events of that step."""
        me = (sp.x, sp.y)
        if self.footstep_timer > 0:
            self.footstep_timer -= 1
        for x, y, speed in getattr(sp, 'footsteps', ()):
            if self.footstep_timer <= 0:
                self.footstep_timer = FOOTSTEP_DELAY
                self.play(self.rng.choice(FOOTSTEPS), clamp(speed, 0.15, 1.0), 1.0, (x, y), me)
        if getattr(sp, 'lasered', False):
            self.play(LASER, 1.0, self.rng.uniform(0.95, 1.05))
        if getattr(sp, 'fired', False) and not self.mixer.playing(self.web_sound):
            self.web_sound = self.play(self.rng.choice(WEB_SHOT), 1.0, self.rng.uniform(0.9, 1.1))
        dv = getattr(sp, 'impact', 0.0)
        if abs(dv) > 1:
            g = clamp((abs(dv) - 4) / 10, 0.0, 1.0)
            if g > 0:
                at = getattr(sp, 'impact_at', None) or me
                metal = material(getattr(sp, 'impact_key', None)) == METAL
                self.play(self.rng.choice(IMPACT_DEFAULT if metal else IMPACT_SOFT), g, 1.0, at, me)
        wv = getattr(sp, 'weaver', None)
        if wv is not None:
            self.web_notes(wv.strands, me)
        for ev in events:
            if ev[0] == 'snap':
                s = ev[1]
                mid = ((s.a.x + s.b.x) / 2, (s.a.y + s.b.y) / 2)
                self.play(WEB_SNAP, 1.0, clamp(1 / (max(s.current(), 1) / 75), 0.01, 100), mid, me)
            elif ev[0] == 'cut':
                self.play(WEB_SNAP, 1.0, clamp(1 / (max(ev[1].length, 1) / 75), 0.01, 100), ev[2], me)

    def web_notes(self, strands, me):
        """oWeb_Step_0 L82-L114: a plucked web plays aTwang at its midpoint, tuned to its tension; while the note
        rings its pitch follows the web (lerp 0.25) and its gain the web's vibration (lerp 0.1, at most 0.5)."""
        for s in strands:
            ratio = (1.0 / (s.length / 75.0)) * (s.current() / s.length)
            gain = clamp(s.avg_slack_v * 2, 0.0, 1.0)
            if ratio > 1.5:
                gain /= ratio * ratio
            if s.note_due:
                s.note_due = False
                if self.mixer.playing(s.note):
                    self.mixer.fade_out(s.note, 50 / max(ratio, 1e-6))
                mid = ((s.a.x + s.b.x) / 2, (s.a.y + s.b.y) / 2)
                s.note = self.play(PLUCK, 1.0, m.get_pitch_in_tune(ratio), mid, me)
                if s.note is not None:
                    s.note.set(gain=gain)
            elif s.note is not None:
                v = s.note
                if not self.mixer.playing(v):
                    s.note = None                            # playing_note = audio_is_playing(note)
                elif v.release is None:
                    v.set(gain=clamp(v.gain + (gain - v.gain) * 0.1, 0.0, 0.5),
                          pitch=clamp(v.pitch + (m.get_pitch_in_tune(ratio) - v.pitch) * 0.25, 0.01, 100))

    def all_names(self):
        return FOOTSTEPS + WEB_SHOT + [WEB_SNAP, LASER, PLUCK] + IMPACT_DEFAULT + IMPACT_SOFT


class QtOutput:
    """Pushes the mixer to the default audio device from a Qt timer (no extra threads). Silent if unavailable."""

    def __init__(self, mixer, parent=None, latency=0.06):
        from PySide6 import QtCore, QtMultimedia
        self.mixer = mixer
        self.error = None
        self.sink = self.io = None
        fmt = QtMultimedia.QAudioFormat()
        fmt.setSampleRate(mixer.rate)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QtMultimedia.QAudioFormat.Int16)
        dev = QtMultimedia.QMediaDevices.defaultAudioOutput()
        if dev.isNull() or not dev.isFormatSupported(fmt):
            self.error = 'no audio output for 44.1 kHz stereo 16-bit'
            return
        self.sink = QtMultimedia.QAudioSink(dev, fmt, parent)
        self.sink.setBufferSize(int(mixer.rate * latency) * 4)
        self.io = self.sink.start()
        if self.io is None:
            self.error = 'audio sink did not start (%s)' % self.sink.error()
            self.sink = None
            return
        self.timer = QtCore.QTimer(parent)
        self.timer.timeout.connect(self.pump)
        self.timer.start(10)

    def pump(self):
        if self.io is None:
            return
        n = self.sink.bytesFree() // 4
        if n <= 0:
            return
        if not self.mixer.voices:
            self.io.write(b'\0' * (n * 4))   # keep the device fed with silence (no underrun clicks)
            return
        self.io.write(self.mixer.render_bytes(n))

    def stop(self):
        if self.sink is not None:
            self.timer.stop()
            self.sink.stop()
            self.sink = self.io = None
