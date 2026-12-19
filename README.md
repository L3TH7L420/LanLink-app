# BiggieConnect

A tiny remote-desktop between **your own two PCs** over your home LAN. One app,
two modes:

- **Host** – runs on your 2nd (weaker) PC and shares its screen.
- **Viewer** – runs on this PC, shows the other screen, and lets you control it
  with your mouse and keyboard.

No GPU encoding, no internet/relay server — frames go straight across your LAN.

## Build the .exe (do this once, on Windows)

1. Install Python 3.9+ (tick **"Add Python to PATH"** during install).
2. Double-click **`build.bat`**.
3. When it finishes you'll have **`dist\BiggieConnect.exe`** — a single file.
4. Copy that `BiggieConnect.exe` to both PCs.

## Use it

**On your 2nd PC (the one you want to control), one-time setup:**
1. Run `BiggieConnect.exe` → **Share this PC (Host)**.
2. First run, Windows Firewall will ask — allow it on **Private networks**.
3. Tick **"Start automatically when Windows starts (minimized)"**.
4. That's it. From now on the PC boots straight into a hidden background
   process that lives in the system tray — no window ever opens. It just hums
   along like any other task in Task Manager, waiting for you, and it announces
   itself on the LAN the whole time so you never type an IP.

**On this PC, whenever you want in:**
1. Run `BiggieConnect.exe`. It finds your 2nd PC on the LAN and **connects
   automatically** — straight into the control panel, no IP typing.
2. The panel stays open with two tabs:
   - **Screen** — the live view; click and type to drive the other PC.
   - **Files** — browse its drives, Download files down, Upload files up.
3. The **Disconnect / Connect** button (top-right) turns the stream on and off
   without closing the panel. It only drops when you press it — idle/AFK no
   longer disconnects you, and brief network blips reconnect silently.
4. Closing the window ends the session.

(If auto-connect finds nothing, you get a menu — **Control another PC** scans
again and lists what it finds, with a manual IP box as a fallback.)

## How it stays light when idle, fast when used

- **Not connected:** the host just waits on the network — essentially 0% CPU
  and almost no RAM. That's why leaving it on startup costs you nothing.
- **Connected:** it streams up to **60 fps** and uses resources freely. A frame
  that's pixel-identical to the last one isn't re-encoded (nothing changed), but
  it re-checks every 1/60s so motion is instant. `TCP_NODELAY` keeps mouse,
  keyboard, and frames low-latency.

## Tuning (optional)

Open `host.py` and change the defaults near the top:

- `TARGET_FPS` – max frame rate while connected (default 60).
- `QUALITY` – JPEG quality 1–95 (default 60). Lower = less bandwidth/CPU.
- `SCALE` – 1.0 = native resolution. Set `0.75` to send a smaller image if the
  2nd PC struggles to keep up at full res.

## Workspace layout (v1.1.0)

The viewer is a workspace: a left **sidebar** (Home / Files / Chat / Settings +
a device card and Switch PC), a top status bar, and a **Home** screen where the
live view is one contained panel next to a Connection stats card and placeholder
tiles for **System info** and **Clipboard sync** (coming soon). Fullscreen on the
screen panel hides the chrome for a big view; Esc exits.

On the Home screen panel's toolbar:

- **Draw** — toggle on, pick Red / Green / Blue, and drag to draw on the other
  PC's screen. The marks appear as a see-through, click-through overlay on their
  side (they can keep using the PC under it). **Clear** wipes it.
- **Game mode** — toggle for games that capture/hide the cursor (most FPS). It
  switches the mouse from absolute positioning to *relative* movement and hides
  your local cursor, so aiming works. There's a **hotkey** (default **F10**) that
  toggles it from anywhere — change it in the **Settings** tab (click Change,
  press a key; **Esc cancels** the rebind). Press the hotkey again, or
  Disconnect, to get your normal pointer back.

- **Control lock** (🔓/🔒 button) — locks input so moving your mouse over the
  view *doesn't* move their cursor. Drawing still works while locked — handy for
  pointing things out without taking over.
- **Fullscreen** (⛶) — blows the view up to the whole screen; Esc or the button
  exits.

**Chat** tab — type with your keyboard here; a small chat window pops up
bottom-right on the host's screen, and they can type back to you.

## Auto-update from GitHub

The app checks for a new version **every 10 minutes** and updates itself. The
plumbing:

- `version.py` holds the current version (e.g. `1.0.0`).
- `.github/workflows/build.yml` runs on every push to `main`: it builds
  `BiggieConnect.exe` with PyInstaller and publishes it as a GitHub **Release** tagged
  `v<version>`.
- `updater.py` (running inside the app) polls the repo's latest release; if the
  tag is newer than the running build, it downloads the new `BiggieConnect.exe` and
  swaps it in on a 2-second restart.

**One-time repo setup** (the session that built this couldn't create the repo
for you). On a PC with Git + the GitHub CLI:

```
cd C:\Users\brand\Documents\Projects\BiggieConnect
gh repo create L3TH7L420/LanLink-app --public --source=. --remote=origin --push
```

(or make an empty `BiggieConnect` repo on github.com and `git push` to it). The push
triggers the build; a release appears a few minutes later and auto-update is
live. To ship an update later, bump the number in `version.py` and push — every
running copy updates itself within 10 minutes.

> If your repo name/owner ever differs, change `REPO` at the top of
> `updater.py` to match.

## Notes

- Both PCs must be on the **same LAN**. If they're on 2.4GHz vs 5GHz Wi-Fi bands
  of the same router that's still fine; different subnets/VLANs won't see each
  other.
- The host controls the normal desktop. Windows UAC prompts (the dark "Do you
  want to allow…" screen) won't accept remote input unless `BiggieConnect.exe` is run
  as administrator — a Windows security rule, not a bug.
- Only one viewer connects at a time.
