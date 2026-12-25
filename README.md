<p align="center">
  <img src="docs/media/Webbed.jpg" alt="Desktop Playground: Webbed" width="100%">
</p>

<p align="center">
  <img alt="Windows 10/11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4?logo=windows&logoColor=white">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776ab?logo=python&logoColor=white">
  <img alt="PySide6" src="https://img.shields.io/badge/UI-PySide6-41cd52?logo=qt&logoColor=white">
  <img alt="267 tests" src="https://img.shields.io/badge/tests-267%20passing-brightgreen">
  <img alt="Fan project" src="https://img.shields.io/badge/fan%20project-no%20game%20assets-orange">
</p>

**The spider from *Webbed* (2021), loose on your Windows desktop.**

It walks on your windows, jumps between monitors, grapples onto buttons and images inside apps and web pages,
spins webs between windows, drags them around, climbs its own threads, swings, shoots lasers and rides a
skateboard. The physics isn't approximated by eye. It is recovered from the original game's compiled code and
checked against recordings of the real game.

[Quick start](#quick-start) · [Controls](#controls) · [Troubleshooting](#troubleshooting) · [How it works](#how-it-works) ·
[Status](#status)

> This is a fan project. It is not affiliated with Sbug Games, and **it contains no assets from *Webbed***. You
> need your own copy of the game; the sprites are read at runtime from a local extraction that never enters this
> repository.

---

## What it does

| | |
|---|---|
| 🕷️ **Lives on top of everything** | One transparent, always-on-top, click-through overlay per monitor. Your mouse and keyboard still reach your apps until you take control. |
| 🪟 **Windows are terrain** | Window tops are floors, sides are walls, and the bottom edge is a one-way ledge, so the spider can jump up *into* a window. Windows it stands on carry it when you move them. |
| 🧭 **Sees inside apps** | Buttons, images, list items and text blocks become platforms and anchor points. Read from the app's own structure (Windows UI Automation), not from screen pixels. |
| 🌐 **Sees inside web pages** | An optional browser extension sends element *rectangles only* (no text, no URLs) for exact, scroll-perfect platforms in Chrome, Edge, Opera and Brave. |
| 🎯 **Grapple like the game** | Hold to shoot a web at the cursor and get pulled. Two crosshairs: one at the mouse, one where the web will actually hit. |
| 🕸️ **Weave real webs** | Aim between two points to string a thread. Threads are taut, join where they cross, sprout connector strands to nearby webs, bend around window corners, and **pull windows** when loaded. |
| 👀 **Laser eyes** | The game's laser: shots fly at the cursor and slice through your webs; cut threads drop, swing from what they still hang on and fade out. |
| 🧗 **Walk on threads, swing** | Touch a thread and it becomes the floor at any angle: the spider turns to stand on it (upside down underneath), walks along it and across junctions, and the thread sags and bounces a little under it. Swing on the weave strand, reel in and out. Grappling a thread holds it without adding a knot. |
| 🔊 **The game's sounds** | Footsteps, web shots, laser eyes, plucked and snapping threads (each web rings a note tuned to its tension) and hard landings, played by the game's own rules (which sound, when, how loud, at what pitch). Read from your copy at runtime. |
| 🛹 **Skateboard** | The original board's deck and wheel geometry: push, ollie, kickflip, and get towed by your own grapple. |
| 🖥️ **Multi-monitor, high DPI** | Every monitor gets its own overlay; the spider crosses where monitors meet. |
| 📜 **Scroll-proof** | Webs anchored to a page or app stay pinned to the content as you scroll. |

## In 30 seconds

1. Extract the sprites from your copy of *Webbed* once ([step 1 below](#quick-start)).
2. Double-click `run.bat`. The spider drops onto your taskbar.
3. Press `Ctrl+Alt+C`, then **hold left mouse** to grapple, **hold right mouse** to weave a thread, **hold middle
   mouse** to cut it with your eyes. `Esc` gives your mouse and keyboard back.

## Quick start

Requirements: Windows 10/11, Python 3.11+ and a copy of *Webbed* (Steam app 1390350).

```powershell
pip install PySide6 comtypes numpy pywin32
```

**1. Extract the sprites and sounds from your own copy (once).** Using
[UndertaleModTool](https://github.com/UnderminersTeam/UndertaleModTool)'s CLI and the script in this repository,
write them to a folder *outside* the repo:

```powershell
$env:DP_OUT = "$env:USERPROFILE\DesktopPlaygroundLocal\extracted\webbed_7679547"
UndertaleModCli load "C:\Program Files (x86)\Steam\steamapps\common\Webbed\data.win" -s tools\extract\ExportWebbed.csx
```

That folder is the default; point elsewhere with `--assets <folder>` or the `DP_ASSETS` environment variable.

**2. Run it:** double-click `run.bat` (it installs the Python packages on first run), or from the repository root:

```powershell
python -m desktop
```

`run.bat` passes options through, e.g. `run.bat --mute`. After the first run you can double-click `start.pyw` instead,
which starts without a console window.

The spider drops onto your taskbar. Press **Ctrl+Alt+C** to take control.

It hides itself on any monitor where a game, video or presentation is fullscreen, and adapts when monitors are
plugged in, unplugged or rescaled. Everything it prints also goes to
`%USERPROFILE%\DesktopPlaygroundLocal\logs\desktop.log` (the previous run is kept as `desktop.log.1`); attach that
file when reporting a problem.

## Settings

Click the **spider icon next to the clock** (Windows may tuck it under the `^` arrow) for the settings; right-click it
for a menu. Changes apply at once and are saved in `%USERPROFILE%\DesktopPlaygroundLocal\settings.json`.

| Setting | What it does |
|---|---|
| Size | How large the spider and its webs are drawn (1x to 6x) |
| Sound, volume | Sound effects on or off, and how loud |
| Stand on things inside apps and web pages | Off: window edges only, less CPU |
| Keep webs after closing | Your webs come back the next time you start the app |
| Start when I sign in to Windows | Off by default; adds one entry for your user account and removes it again |

Webs on the screen edges always come back. An end on a window or page comes back while that same window is still open;
after it was closed (or the PC restarted), that end hangs loose.

## Controls

**Global hotkeys** (always active, never sent to other programs):

| Keys | Action |
|---|---|
| `Ctrl+Alt+C` | Control mode on / off |
| `Ctrl+Alt+S` | Summon the spider to the mouse cursor |
| `Ctrl+Alt+B` | Drop a skateboard at the cursor (up to 3) |
| `Ctrl+Alt+D` | Debug view: show every collider and where it came from |
| `Ctrl+Alt+V` | Sound on / off |
| `Ctrl+Alt+Q` | Quit |

**In control mode** the overlays capture keyboard and mouse on every monitor. `Esc` hands them back.

| Input | Action |
|---|---|
| `A` `D` / `←` `→` | Walk (in the air: steer) |
| `Space` | Jump |
| `W` / `↑`, `S` / `↓` | Climb a thread, reel the swing rope in / out; `S` also drops through a ledge |
| **Hold left mouse** (or `E`, `F`, `Shift`) | Grapple at the cursor |
| **Hold right mouse** (or `Q`) | Weave a permanent web; release to fix the second end |
| **Hold middle mouse** (or `R`) | Laser eyes: cut woven threads; the cut pieces swing loose and fade away |
| `X` | Clear all webs |
| `B` | Skateboard at the cursor |
| `T` | Kickflip (in the air, after an ollie) |

### Command-line options

| Option | Meaning |
|---|---|
| `--scale 3` | Screen pixels per game pixel, for this run only (default: the Size setting) |
| `--assets <dir>` | Location of the extracted sprites |
| `--controls` | Start in control mode |
| `--debug` | Start with the debug view on |
| `--mute` | Start with sound off |
| `--no-uia` | Don't read app/page structure (windows only; lowest CPU) |
| `--vision` | Experimental: screen-pixel checks and visual rectangle detection (more CPU) |

## Browser extension (optional)

UI Automation already finds page elements in most browsers. The extension makes them exact and updates them
on every scroll. It sends **only rectangles and a coarse kind** (image / link / button…) to `127.0.0.1`. It never
reads text, URLs, form values, cookies or history, and never changes the page.

```powershell
python browser\install_bridge.py
```

Then load `browser\extension` as an unpacked extension (Developer mode) and reload your tabs. Full details,
privacy notes and troubleshooting are in [browser/README.md](browser/README.md).

## Troubleshooting

| Symptom | Fix |
|---|---|
| Nothing appears | Check `%USERPROFILE%\DesktopPlaygroundLocal\logs\desktop.log`. A `sprite metadata not found` error means the extraction step was skipped or is in another folder: pass `--assets <folder>`. |
| `run.bat` closes at once | Python isn't installed or isn't on `PATH` (`py -3` or `python`). Install Python 3.11+ from python.org and tick "Add to PATH". |
| A hotkey does nothing | Another program already owns that key combination. The log says `WARNING: Ctrl+Alt+X is already taken by another program`. |
| No sound | `Ctrl+Alt+V` toggles it; `--mute` starts with it off. Sounds are read from the same extraction as the sprites. |
| The spider vanishes on one monitor | That is the fullscreen guard: it hides while a game, video or presentation covers a monitor. |
| High CPU in a busy app | Start with `--no-uia` to stop reading app structure (windows only). |
| Can't click anything | You are in control mode. Press `Esc` or `Ctrl+Alt+C`. `Ctrl+Alt+Q` quits. |

## FAQ

**Does it touch my windows or files?** It draws a click-through overlay and reads window rectangles and app
structure. It never injects input into other apps, and the browser extension never reads page content.

**Why Python?** The physics runs at 60 Hz on a handful of bodies, and the overlay is Qt. Python is nowhere near
the bottleneck, and it keeps the recovered formulas readable next to the tests that check them.

**Is it the real game?** No. It is a separate program that re-implements the game's recovered rules. You need your
own copy of *Webbed* for the art and sound.

## How it works

```mermaid
flowchart LR
    subgraph Sources
        W[Top-level windows<br/>Win32]
        U[Apps & pages<br/>UI Automation]
        B[Web pages<br/>browser extension]
    end
    W --> WD[World<br/>boxes · one-way ledges · anchors]
    U --> WD
    B -->|127.0.0.1:47811| WD
    WD --> S[Spider<br/>recovered Webbed physics, 60 Hz]
    WD --> N[Web network<br/>taut strands · junctions · corner wrap]
    WD --> K[Skateboard<br/>rigid body]
    N -->|tension| WM[Window dragging]
    S --> O[Per-monitor overlays<br/>PySide6, click-through]
    N --> O
    K --> O
```

Every detector produces the same kind of collider (solid box, one-way platform, or web-only anchor), so the spider,
webs and skateboard don't care whether a ledge is a window, a toolbar button or an image on a web page.

### Faithful to the original

The game is a GameMaker YYC build: its logic is compiled to native code, so there is no bytecode to decompile.
The physics constants and formulas were recovered by lifting the compiled code and reading the game's object data,
then checked against frame-by-frame recordings of the running game:

- gravity 10 m/s² at 0.03 m/px, quadratic drag, Box2D-style 60 Hz integration;
- walking force, friction and the terminal speed of 3.194 px/frame;
- jump impulse, air steering, the grapple's pull curve (including close range) and web tension and breaking rules;
- the skateboard's deck, wheels, densities, damping and push forces.

Anything that is a desktop invention rather than recovered behaviour is marked `DESKTOP` or `APPROX` in the
source. The full record is in [docs/P1_REVERSE_ENGINEERING.md](docs/P1_REVERSE_ENGINEERING.md).

## Repository layout

| Path | Contents |
|---|---|
| [`desktop/`](desktop) | The desktop app: overlays, spider, webs, skateboard, colliders, window / UIA / browser sources |
| [`sim/webbed_model.py`](sim/webbed_model.py) | The recovered physics model, shared by the app and the tests |
| [`browser/`](browser) | MV3 extension, native-messaging host and installer |
| [`tests/`](tests) | Unit tests, plus regression tests against reference recordings |
| [`tools/recon/`](tools/recon) | Analysis tools for the YYC executable (function tables, lifter, Ghidra labels) |
| [`tools/reference/`](tools/reference) | Read-only recorder that captures the real game's physics for comparison |
| [`tools/extract/`](tools/extract) | UndertaleModTool export script |
| [`docs/`](docs) | Recon notes, reverse-engineering log, reference test procedure, symbol inventories |

## Tests

```powershell
python -m unittest discover -s tests
```

Tests that compare against recordings of the original game are skipped when no captures are present.

## Status

A working prototype, under active development. Next up:

- [ ] Tuning pass from live play (web stiffness, window drag, CPU use of the app scanner)
- [x] The game's leg gait and its footstep, web and impact sounds
- [x] Laser eyes; plucked webs wobble and ring a tuned note
- [x] Sparks off window edges when it lands, jumps or sticks a web (the game's metal surfaces)
- [x] The rest of the spider animation (leg reach, breathing, head follows the cursor, air and web poses)
- [ ] Ride skateboards found in pictures; draw your own ramps
- [x] Launcher without a console, settings window, start with Windows, saved webs

## Legal

*Webbed* and its art, sound and code belong to Sbug Games. This repository contains only original code, the
measured facts and numbers needed for compatibility, and tools that operate on a copy of the game you own. It ships no
game assets and no decompiled game code; `.gitignore` keeps extractions and lifted code out of the repository.
