# Contactless Airspeed Sensor (COMP0219, Stage 2)

A ping pong ball hangs on a straw from a hinge between two pillars, and the wind pushes it downstream. The Raspberry
Pi 5's HQ camera watches it side-on. The Pi turns **how far the ball has moved from where it hangs in still air**
into m/s, and streams `speed,uncertainty` at 200 lines a second over 115200 baud to the TA's Wind Tunnel Logger.

Demo 17 Dec 2026, report 21 Dec 16:00. The brief, as requirements: [`docs/brief.md`](docs/brief.md). The design and
its numbers: [`docs/algorithms.md`](docs/algorithms.md).

**New here? Open [`guide/index.html`](guide/index.html) in a browser first**: a step-by-step walkthrough with screenshots,
from switching the Pi on to recording the final run. Then read [Where everything is](#where-everything-is) and
[A tunnel session](#a-tunnel-session). The
tracker is one file, [`pi/track_ball.py`](pi/track_ball.py), its calibration is one file,
[`pi/calibration.json`](pi/calibration.json), and a tunnel session runs from one page on the Pi:
`python3 session.py` ([the session console](#the-session-console-pisessionpy)).

## Where everything is

In this repo (`cw2/`):

| Path | What it is |
| --- | --- |
| `pi/track_ball.py` | **The tracker.** Runs on the Pi: finds the ball, turns its shift into m/s, streams it, and with `--record` saves every frame. Settings at the top |
| `pi/calibration.json` | **The calibration** the tracker loads at start: `K`, `ARM_MM`, `MM_PER_PX`, the ball's colour, exposure, gain. See [Calibration](#calibration) |
| `pi/session.py` + `session.html` | **The session console** on the Pi: readiness checks, Start/Stop run, live scores, every run scored, fit and apply calibration, a copyable text report. See [below](#the-session-console-pisessionpy) |
| `pi/runfiles.py` | Reads and scores the run files (shared by the console and `live_compare.py`) |
| `pi/vdas_log.py` | Reads the tunnel's VDAS box (the true speed) on the Pi, so the camera and the truth share one clock |
| `pi/live_compare.py` | Plots the camera against the tunnel live while both record, with the logger's MSE, or replays a finished run |
| `pi/tap_test.py` | Still-air tap test: hinge, arm in pixels (so the pixel scale), natural frequency, damping, friction |
| `aircam` | The laptop's command: `./aircam install`, `./aircam fit` (calibrate from a run), `./aircam tunnel`. Also the older `aircam real/sim` system ([Older tools](#older-tools-aircam-real-aircam-sim-the-screen-simulator)) |
| `pi/aircam/` | Library behind `aircam`: the fit (`fit.py`), the law (`models.py`), demo scoring (`demo.py`), and the older system |
| `pi/tests/` | Tests (`cd pi && SDL_VIDEODRIVER=dummy ../.venv/bin/python -m pytest -q tests`) |
| `data/tunnel/<session>/` | Recordings from tunnel sessions: frames, VDAS, video. See [Recordings](#recordings-where-they-are-and-how-to-use-them) |
| `viewer/serve.py` | A local web page for every recording in `data/tunnel/`: speeds, scores, the video in sync |
| `docs/lens-calibration.md` | The week 7 lens calibration: how to redo it and what to accept |
| `prototype/README.md` | The physical rig: what the software needs from it, and the as-built numbers |
| `evidence/` | Photos and videos for the report |
| `guide/` | The walkthrough for a new teammate (`index.html`, open it from disk) and the script that remakes its screenshots |

On the Pi (user `comp0219`):

| Path | What it is |
| --- | --- |
| `~/COMP0219_Group6/cw2/pi/` | This repo. `git pull` here to get new code **and** a new calibration |
| `~/track_ball_runs/` | Everything `--record` and `vdas_log.py` write: `frames_*.csv`, `video_*.avi` + `video_*.csv`, `run_*_aligned.csv`; and the console's `session_<id>.json`, `session_<id>_report.txt`, `session_<id>_{tracker,vdas}.log`, `calibration_history.jsonl` |
| `~/track_ball_reference.json` | The saved set-up (rest position, ball size, focus) each run is checked against. Press **S** in `--show` |
| `~/comp0219` | The week 6 venv (apt packages). `python3` works too |

## Install once

```bash
# Pi
git clone https://github.com/Harrishayy/COMP0219_Group6.git ~/COMP0219_Group6
cd ~/COMP0219_Group6/cw2 && ./aircam install   # apt packages, the venv, the serial port
sudo apt install python3-matplotlib wl-clipboard   # live_compare.py; the console's Copy report
sudo reboot                                    # first time only: turns on the serial port
rpicam-hello --list-cameras                    # must list imx477; if not, power off and reseat the cable
# VDAS box on the Pi's USB: let vdas_log.py open it without sudo
echo 'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1781", MODE="0666"' | sudo tee /etc/udev/rules.d/99-vdas.rules
sudo udevadm control --reload && sudo udevadm trigger   # or each boot: sudo chmod a+rw /dev/hidraw*

# laptop
cd cw2 && ./aircam install                     # .venv for the fit, live_compare --replay, the viewer and the tests
```

Wiring: the Pi's header pin 8 (TXD) to the USB–UART adapter's RX, pin 6 (GND) to its GND, the adapter into the laptop.

## A tunnel session

Tunnel time is short (about 10 minutes), so everything before the fan is done beforehand, and the runs are driven
from the [session console](#the-session-console-pisessionpy). Before the slot:

```bash
cd ~/COMP0219_Group6 && git pull               # the latest code and calibration (Pi)
cd cw2/pi && python3 session.py                # the console opens in Chromium on the Pi's screen
```

(At login the Pi opens it by itself, in Final run demo: `pi/deploy/tunnel-session.desktop`, copied to
`~/.config/autostart/`.)

1. **Set up** (fan off): the camera live in the page, nothing logged. Click the middle of the ball: the tracker
   takes its colour there. The green circle should sit on the ball and the mask (right half) be one white disc; if
   not, click again. Hold the ball out to ~60° to check the whole swing stays **inside the frame** (9 Dec run 2 lost
   every high hold at the edge). **Confirm** keeps the colour in `calibration.json` and ends set-up.
2. The bar says **READY** (green). If not, it says what isn't (the **Checks** dropdown has the detail, and *Stop it*
   for a stray tracker).

In the slot, per run (each ~3–4 minutes):

3. Fan off, tap the pendulum and let it hang still (hinge friction can hold it off its rest: 10 Dec run 2), then
   **Start run**. The banner goes amber (FAN OFF — rest 1 s, VDAS zero 5 s), then blue
   **RECORDING**. Run the demo protocol ([`../cw1/docs/demo-protocol.md`](../cw1/docs/demo-protocol.md)).
4. **Stop.** Within seconds the console shows the run's logger MSE as sent, with the calibration in the file, and the
   `K` that fits it (arm held, at the file's `MM_PER_PX`). **Use this K** writes it to `calibration.json`.
5. **Start run** again: this run uses the new `K` (a running tracker also picks a change up within a second), so its
   MSE checks the calibration on data it wasn't fitted to. Record the protocol in the other order too.

After the slot: **Runs → Copy report**, and commit the calibration from the laptop (the report's `--set` line).

**The final run demo** (the assessed run: the VDAS box goes into the TAs' laptop and their Wind Tunnel Logger
records and scores it; the Pi only streams). Switch the console to **Final run demo** (it opens in it at boot):

1. The serial cable on the Pi's pins 6/8/10; on their laptop the logger connects to its port.
2. **Set up**, click the ball, **Confirm** (as above).
3. Fan off, tap the pendulum, let it hang still: **Stream to logger**. The first second sets the zero; the picture
   taken then shows what was locked on, and the ticks: ball found, Zero ✓, ball inside the picture, serial
   streaming at 200 lines/s, camera fps. Zero ✗? Tap the pendulum, wait, **Zero** (refused once above 2 m/s:
   the fan is probably on).
4. They zero the tunnel, start the fan, Start Logging. **Stop** after their Stop & Save. The frames file is kept for
   the report; no video is recorded (it costs frames).

In Final run demo the calibration is locked (only Set up's Confirm may change the ball colour).

The same by hand, without the console (three terminals on the Pi, Ctrl+C or `pkill -f` to stop):

```bash
python3 track_ball.py --record     # waits 1 s for the rest position, then tracks and saves every frame
python3 -u vdas_log.py             # zeroes the VDAS for 5 s with the fan off, then records the true speed
python3 live_compare.py            # the camera against the tunnel, live (matplotlib)
python3 vdas_log.py --pair         # after: the _student.csv that ./aircam fit pairs with
```

Then on the laptop: `./aircam fit data/tunnel/<session>/run_…_aligned.csv --frames data/tunnel/<session>/frames_….csv
--pin-arm`. `./aircam tunnel comp0219@<Pi address>` is the ssh version, with VDAS on the laptop (eduroam blocks ssh
to the Pi, so it needs another network).

## The session console: `pi/session.py`

One screen on the Pi, driven by buttons, so nothing needs Ctrl+C or Shift (Pi Connect drops both). It only listens
on the Pi itself (`http://localhost:8220`). Two modes: **Practice** (calibrating, VDAS on the Pi) and **Final run
demo** (handing over to the TAs' logger).

| Part | Shows / does |
| --- | --- |
| Bar | The state (READY / NOT READY and why, SET UP, STREAMING or RECORDING m:ss, SAVING, FAILED) and what to do next. **Practice / Final run demo**. **Set up** → **Confirm**; **Stream to logger** (Final run demo: tracker `--record --no-video`); **Start run** (tracker `--record` + VDAS) and **Stream** (Practice); **Zero**; **Stop**; **Live video: on/off** |
| Picture | The camera with the tracking drawn on it (green circle = ball, blue cross = its rest, yellow box = where it looks) beside the colour mask. Live during Set up and with Live video on, else the picture taken at the zero. Click the ball to select it |
| Right side | The speed ± its uncertainty (Practice: also the tunnel and the run's logger MSE), the ticks, a 60 s chart (red where the ball touches the edge), the tracker's last line |
| Calibration ▾ | The values (hover a name for its meaning), **Edit** (with a note), **Undo**, every earlier version in a list with **Use** |
| Runs ▾ | Practice: every recording in `~/track_ball_runs`: MSE as sent, MSE with the calibration now in the file, **Fit**, **Use K**; **Copy report** (to the Pi's clipboard; Pi Connect's *Copy from remote* brings it to the laptop) |
| Checks ▾ | Camera free (*Stop it* for a tracker started elsewhere) and found, VDAS, serial port, disk, clock, reference, the calibration and whether it is committed; where runs are saved |

What each run leaves in `~/track_ball_runs/`, besides its frames, video and VDAS files:
`session_<id>.json` (every file, the calibration at the start and each change during the run, the scores, the fit,
the holds, the tracker's last lines), `session_<id>_report.txt`, `session_<id>_tracker.log` and `_vdas.log`
(their whole terminal output), and `calibration_history.jsonl` (every change and undo, with the run it happened in).

**No recording is ever deleted or written over.** Nothing in the code deletes a file. New files never replace old
ones (a taken name gets `_2`, `_3` …; a fit's `_matched.csv` gets a time stamp). A finished frames, video and VDAS
file is made read-only by the scripts themselves. The console also makes each finished run's files immutable
(`chattr +i`, where the Pi's passwordless sudo allows: even `rm` then fails; `sudo chattr -i <file>` undoes it).
`calibration_history.jsonl` and `reference_history.jsonl` only ever grow (`chattr +a`), and the calibration itself
is in git. The disk is checked before each run, and the page warns if it gets below 1 GB. Copy each session to the
USB stick too.

Try it on any machine, no camera or tunnel: `python3 session.py --fake` replays 9 Dec run 2 as if live (runs and a
copy of the calibration go to a scratch folder).

## Calibration

Everything the tunnel or the bench measures is in **`pi/calibration.json`**, not in the code. The tracker prints it
when it starts. Each frames file's `# track_ball …` line records the values that run used.

| Key | What it is | Measured by |
| --- | --- | --- |
| `K` | The law's gain, m/s: `v = K·√(tanθ / (Cd(v)/0.47 + β·cosθ))` | `./aircam fit` on a tunnel run |
| `ARM_MM` | Hinge to ball centre, mm | A ruler (CAD: 114) |
| `MM_PER_PX` | Pixels to mm in the swing's plane. `null`: from the ball's width (approximate, below) | `tap_test.py` (arm in px) and the ruler |
| `BETA`, `CD_FROM_RE` | Straw drag relative to the ball's; follow the sphere's Cd(Re) | CAD notes; keep unless a fit says otherwise |
| `CORR` | The speed curve on top of the law, `[g, a, b]`: `v · (g + a·x + b·x²)`, `x = v − 6` held at 2–11 m/s (0 stays 0). `null`/absent = off | Console: Runs → **Fit curve** on several runs |
| `CAL_REL` | The calibration's relative error, in the uncertainty sent | The fit's σ / speed |
| `LOWER`, `UPPER` | The ball's colour range, HSV | Click the ball in `--show` |
| `EXPOSURE_US`, `GAIN` | Fixed camera exposure and gain | By eye in `--show` |
| `TAG`, `TAG_MM` | Measure the ball against the AprilTag on the rig (`true`/`false`), and the printed tag's side in mm | **Tag: on/off** in the console; a ruler |

**The easy way is the console** (Practice mode; Final run demo locks it):

- **Saved calibrations** (`pi/calibrations/*.json`, in git, so the team shares them): each is a set of speed values
  (`K`, arm, pixel size, `BETA`, drag curve, speed curve, `CAL_REL`; never the ball colour or camera settings, which
  belong to the set-up), with a name and a note. **Calibration ▾** lists them with their MSE on every run ticked in
  **Runs** and the mean (best in green). **Use** makes one the calibration in use, which is what the tracker sends to
  the examiners' logger. Change values with **Edit values**, then **Save as new** with a name to keep the result as
  another saved calibration (a taken name is never written over).
- **Calibration ▾ → Edit**: change any value, write why in the note, **Save**. **Undo** takes back the last change.
  The list at the bottom holds every earlier version; pick one and **Use** puts it back (also undoable).
- **Runs ▾ → Fit** on a run: the `K` that fits it (arm held). **Use K** writes it (and turns a speed curve off,
  as a curve is fitted on top of a K).
- **Runs ▾ → tick runs → Fit curve on ticked runs**: the speed curve, with `K` and the law as they are. Each run is
  also scored with a curve fitted on the *other* ticked runs ("unseen"): only if that beats "MSE now" does the curve
  help on a run it hasn't seen, like the demo. **Use curve** writes it.
- **Set up → click the ball → Confirm**: the ball's colour.

A running tracker picks up any change within a second; the **Runs** table re-scores every run with the new values
("now"), which is the check. Every change is logged in `~/track_ball_runs/calibration_history.jsonl`.

Or by hand, on the Pi or the laptop, in `cw2/pi`:

```bash
python3 track_ball.py --cal                                        # show it
python3 track_ball.py --set k=10.8 note="fit of run_…_aligned"     # change values: keys in any case
python3 track_ball.py --set mm_per_px=0.155 arm_mm=114             # several at once
python3 track_ball.py --set lower=8,130,80 upper=24,255,255         # a list (the orange ball's colour)
python3 track_ball.py --set mm_per_px=none                         # back to the ball-width scale
python3 track_ball.py --set corr=0.99762,0.01317,0.00452           # a speed curve; corr=none turns it off
python3 track_ball.py --calibration try.json                       # one run with another file (copy it first)
```

Then share it, so the next run anywhere uses it: `git commit -am "Calibrate: …" && git push`, and `git pull` on the
Pi. If you changed it on the Pi and can't push from there, copy the `--set` line to the laptop and run it there. The
history of every calibration is `git log -p pi/calibration.json`. To go back: `git checkout <commit> -- pi/calibration.json`.

The order to calibrate in, after the camera is fixed and focused ([below](#keep-the-set-up-the-same-for-every-run)):
1. **Scale and arm (bench, no tunnel):** the [tap test](#the-tap-test-measure-the-pendulum-without-the-tunnel) gives
   the arm in pixels. With the arm measured by ruler, `MM_PER_PX = ARM_MM / arm_px`; it prints the `--set` line.
2. **K (tunnel):** record a run (above), fit with `--pin-arm`, apply the printed `--set` line.
3. **Check:** a second run with the new values, scored as is. A fit scored on its own run flatters itself.
4. **Speed curve (optional, tunnel):** with K settled, tick the runs and **Fit curve**. Keep it only if "unseen"
   beats "MSE now".

**What 10 Dec showed (both runs, run 2 from run 1's zero).** With CAD `K` 9.11 the middle speeds are right but the
top reads low: 10 m/s by ~1.1 m/s in both runs, 9 m/s by ~0.45. Holds reached from above are within ±0.1 (one
exception); the big errors are on rising speed, where the dowel's friction holds the ball back. Both runs alone fit
`K` 9.42 (MSE 0.33 / 0.17, from 0.38 / 0.21). More straw drag (`BETA` 1.0, `K` 10.91) bends the top up: 0.29 / 0.17.
A speed curve on top of `K` 9.11 fitted on both: 0.28 / 0.16; fitted on one run and scored on the other it still
helps 8-10 m/s (0.43 → 0.17, 0.50 → 0.25). All four are saved calibrations to choose from. Tap the pendulum before each
Zero; graphite or PTFE dry lube on the dowel would lower the friction.

**Why `MM_PER_PX` matters (found 10 Dec 2026).** Without it the scale is 40 mm / the ball's width in pixels. The
colour mask sees only the lit side of the ball, so on 9 Dec it measured 188 px for a ball ~255–275 px across: every
shift read ~45 % too big. The pendulum's own geometry (hinge to ball, 114 mm ≈ 711–750 px) gives ~0.15 mm/px. With
that scale and the arm held at 114 mm, run 2 fits `K` ≈ 10.8 with logger MSE 0.35 (it was 1.16 as sent). An old run
can be refitted at a new scale: `./aircam fit … --frames … --mm-per-px 0.155 --pin-arm`. The orange ball (since 10 Dec)
fills its mask almost completely (99 % of its pixels pass), so its width is a much better scale than the white
ball's was, but a measured `MM_PER_PX` is still the one to use.

**What the camera's position costs.** If the camera is put back slightly differently after calibrating, from 9 Dec
run 2 (added MSE, 2–10 m/s):

| Change | Added MSE |
| --- | --- |
| 2 % nearer or further (~6 mm) | 0.01 |
| 5 % (~16 mm) | 0.06 |
| 10 % (~31 mm) | 0.27 |
| Turned 10° about the vertical | 0.005 |
| Slid sideways or up and down, or rolled | ~0 (rest is measured every run) |

Distance is what matters. Fix the camera so it goes back within ~5 mm, or measure `MM_PER_PX` again after moving it.

## The AprilTag reference: a nudged camera doesn't change the speed

On 11 Dec the camera moved during a run: afterwards the still ball read 2 m/s (it looked 7 % bigger and 7 mm off
its zero), and the run's error grew from ~0.2 to ~0.8 m/s. Near zero a shift of a few mm already reads ~2 m/s, so
the camera must not move relative to the pendulum. Fix the camera to the rig first; the tag is the safety net.

- **The tag:** print [`docs/apriltag-36h11-id0.pdf`](docs/apriltag-36h11-id0.pdf) at 100 % (check its 100 mm line),
  cut it out **with its white margin**, stick it flat on a part of the rig that never moves (the top of the hinge
  block, not the pendulum), in focus, and in the swing's plane if you can. On 11 Dec a 40 mm tag there was ~168 px
  across and found in ~90 % of frames.
- **What it does** (`track_ball.py`, `TagFollower`): every 4th frame it finds the tag's 4 corners in a window round
  it (OpenCV's `aruco`, family 36h11; the whole picture once a second if it is lost). From the median of its last 15
  sightings (0.5 s) it works out how far the tag's centre has shifted since the zero, and takes that shift back off
  the ball before the ball's shift is measured. So the speed sent to the logger is corrected as the camera moves.
  If the tag is lost, the last correction is kept and the console says so. **Shift only:** until 11 Dec it also
  corrected turn and zoom, but a turn read off a 40 mm tag is noisy, and ~570 px below it at the ball that put the
  ball ~4 px off its rest (0.8 m/s with the fan off, run 125335).
- **11 Dec run 125335 (VDAS):** the tag moved **~23 px (~7 mm) downstream at 9–11 m/s** and ~5 px at 0–2 m/s, so the
  rig (or the camera) moves in the wind. Replayed: as sent 0.52, tag off 0.50, shift-only 0.54 at K 9.11; with K
  refitted 0.49 / 0.47 / 0.46 (shift-only fits K 9.47). The tag is not what limits the MSE: hinge friction is
  (the same tunnel speed read ~1.5 m/s low with the wind rising, ~1.2 m/s high with it falling, and the ball rested
  7 mm from its zero after the fan stopped).
- **On/off:** the **Tag: on/off** button in the console (allowed in Final run demo too) writes `TAG` in
  `calibration.json`; a running tracker switches within a second. **Off is the old behaviour**: the ball against the
  picture. The Zero takes the tag's place at that moment as its reference.
- **What you see:** the tag outlined in magenta in the picture; a tick "Tag following, moved 0.3 px …" (or LOST /
  NOT FOUND); the status line ends in the same. The frames file's `x_px, y_px` are the ball as the correction puts it
  (what the shift was measured from); `x_raw_px, y_raw_px` where it was in the picture; `tag_dx_px, tag_dy_px` how far
  the tag had moved.

## Recordings: where they are and how to use them

**On the Pi**, `~/track_ball_runs/` holds each run's files, named by when they started:

| File | Written by | Columns |
| --- | --- | --- |
| `frames_<date>_<time>.csv` | `track_ball.py --record` | `time_epoch` (mid-exposure, Pi clock), `x_px`, `y_px`, `r_px` (ball centre and radius in the 1332×990 image; empty if lost), `shift_mm`, `speed_mps`, `uncertainty_mps`, then (since 11 Dec) `x_raw_px`, `y_raw_px`, `tag_dx_px`, `tag_dy_px` ([the AprilTag](#the-apriltag-reference-a-nudged-camera-doesnt-change-the-speed)). Each `# track_ball` line gives the calibration and set-up the rows were made with (`K`, `ARM_MM`, `mm_per_px`, `rest_x`, `rest_y`, `ball_px`, …) |
| `video_<date>_<time>.avi` + `.csv` | `track_ball.py --record` | Half-size MJPG of every frame (some dropped: one encoder thread manages ~80 fps); the CSV gives each video frame's `time_epoch` |
| `run_<date>_<time>_aligned.csv` | `vdas_log.py` | `timestamp_epoch` (Pi clock), `ground_truth_mps`, `student_mps` (empty), `cell`, `pa_raw`, `pa_corrected` (raw minus the fan-off zero) |
| `run_…_student.csv` | `vdas_log.py --pair` | `timestamp_epoch`, `value_mps`: the frames' speeds, for `./aircam fit` |

**Copy them to the laptop** into a folder per session, `cw2/data/tunnel/pi_<date>/`:

```bash
mkdir -p data/tunnel/pi_20261217
scp 'comp0219@<Pi address>:track_ball_runs/*20261217*' data/tunnel/pi_20261217/
```

Or a USB stick (`cp ~/track_ball_runs/*20261217* /media/comp0219/<stick>/`). `./aircam tunnel --fetch` copies only
the newest frames file. Keep the `.avi` files out of git (over GitHub's size limit; `.gitignore` drops them): the
viewer makes small MP4s in `mp4/` that are committed instead. The original `.avi` files are on the GitHub Release
[`tunnel-videos-20261210`](https://github.com/Harrishayy/COMP0219_Group6/releases/tag/tunnel-videos-20261210)
(`gh release download tunnel-videos-20261210 -D data/tunnel/videos`; check them with its `SHA256SUMS`).

**Look at them:**

```bash
python3 viewer/serve.py                         # every recording in data/tunnel/: http://localhost:8219
.venv/bin/python pi/live_compare.py --replay 4 --run data/tunnel/pi_20261209_usb/run_20261209_162402_aligned.csv \
    --frames data/tunnel/pi_20261209_usb/frames_20261209_162406.csv                     # replay 4x, with the scores
```

In Python, `aircam.fit.load_frames(path)` gives the frames as arrays (`t`, `x`, `y`, `d` = shift, `v` = speed) with
the header in `meta`, and `aircam.fit.load_run(aligned)` the truth (`t_gt`, `v_gt`).

**The sessions so far:**

| Folder | What | Notes |
| --- | --- | --- |
| `data/tunnel/pi_20261209_usb/` | 9 Dec, white tunnel, VDAS on the Pi | Run 1: `frames_…161431` with `run_…160815` (several frames files cover it; tracking invalid after 16:18:40, a stray click reset the colour). Run 2: `frames_…162406` with `run_…162402`. The ball leaves the frame on run 2's high holds (22 % of frames). Both used the ball-width scale (~45 % too big). The camera moved between runs. The two runs fit `K` 8.4 and 11.3 at the corrected scale: not yet a usable calibration |
| `data/tunnel/pi_20261210_usb/` | 10 Dec, orange ball, VDAS on the Pi: everything off the Pi | `track_ball_runs/` is the Pi's folder (9 Dec files again, plus 10 Dec's sessions, logs, `calibration_history.jsonl`); `tunnel_runs_safe/` the 9 Dec safe copies; `pi_home_logs/` terminal logs. Run 1: `frames_…111428` with `run_…111425` (MSE 0.30 at CAD `K` 9.11, best `K` 8.95). Run 2: `frames_…111637` with `run_…111634` (MSE 1.54: hinge friction held the ball ~12 mm downwind at the zero; with run 1's rest, MSE 0.20 at `K` 9.11). Tap the pendulum before Zero |
| `data/tunnel/pi_20261210_afternoon/` | 10 Dec afternoon, no tunnel: console tests on the Pi | Everything the Pi wrote after the USB copy, sent over the serial cable (checked against `SHA256SUMS`). Three Final run demo streams (`frames_…115148`, `…115919`, `…124748`: fan off, people in front of the camera, so the speeds are not airspeeds) and five Set ups (no frames file), with each session's `.json`, report and tracker log. `calibration_history.jsonl` is empty: no calibration was changed on the Pi |

## Keep the set-up the same for every run

The calibration holds only while the camera keeps the same place, distance from the ball, focus and exposure.

1. **Fix the camera to the plate** with its 1/4" thread or mounting holes, not tape or a clamp. Fix the pillars the
   same way. Mark where it goes, and write the camera-to-ball distance in [`prototype/README.md`](prototype/README.md).
2. **Frame the whole swing.** The ball must stay inside the image from rest to ~60° (10 m/s).
3. **Square it on.** The camera should look straight across the swing. Swing the ball by hand and watch `size` in
   the status line: it should stay within about ±1 % (if the ball drops out of the colour mask, it shrinks too).
4. **Focus, then lock it.** In `--show` the second line gives the ball's edge width: turn the focus ring until it is
   smallest (~2 px is sharp; 9 Dec never got below ~16 px), tighten the locking screws, mark the rings with pen.
5. **Lens calibration** ([`docs/lens-calibration.md`](docs/lens-calibration.md)): `FOCAL_PX`, `CAMERA`,
   `DISTORTION` in `track_ball.py`. Only `tap_test.py` and the distance check use them.
6. **Save the reference:** lighting and colour first, then with the ball at rest press **S**. Later runs warn if the
   rest position moved over 5 px, the ball's width changed over 2 %, the focus over 25 %, or exposure/gain changed.

## The tap test: measure the pendulum without the tunnel

```bash
# Pi, fan off
python3 track_ball.py --record --show   # wait for "Tracking"; tap the ball out to 15-20 degrees, let it ring down
                                        # until still, tap again (3-5 taps), then Q
python3 tap_test.py                     # the newest frames file in ~/track_ball_runs, or give its path
```

It removes the lens's bending, then prints the hinge and the arm in pixels (and the `--set mm_per_px=` line), the
natural frequency, the damping ratio ζ, the bearings' dry friction (the dead band, and what it costs at 2 and 4 m/s),
and where the ball settled after each tap. The weight moment (`MOMENT_GMM`) and air density in `track_ball.py` give
the CAD `K`; the tunnel fit replaces it.

## How the tracker works

Start it with the fan off: it spends its first second measuring where the ball rests. Then, for each frame:

1. **Find the ball** (week 6 lab 3.2): Gaussian blur, HSV, `cv2.inRange`, erode and dilate, `cv2.findContours`, the
   centre of the biggest blob (`cv2.moments`). Only a window round the ball is searched; if lost, a half-size copy of
   the whole frame (`cv2.pyrDown`).
2. **Shift:** distance from rest in pixels × `MM_PER_PX`.
3. **Speed:** from the balance of the wind's push and the pendulum's weight about the hinge (`speed_from_shift()`).
4. **Output:** the latest speed and its uncertainty every 5 ms; the camera's 120 readings a second are each held until
   the next.

Its status line, every second: speed ± uncertainty, shift, the ball's size against rest, the speed's scatter, frames
per second, skipped frames, time per frame, how often the ball was found. Measured on our Pi 5: ~1 ms a frame
tracking, 3.4 ms when lost, 120 frames/s. The `--show` window costs frames: leave it off for scored runs.

## Older tools: `aircam real`, `aircam sim`, the screen simulator

Before `track_ball.py` (2 Dec), `aircam` was the whole system: Hough-circle detection, a filter (hold or Kalman), a live view,
a systemd service, and a screen simulator that the Pi's camera films to rehearse without the tunnel. It still works,
its design work is in `docs/algorithms.md`, and its calibration files are separate (`~/aircam-real.json`,
`~/aircam-sim.json`), so it never touches `pi/calibration.json`.

```bash
aircam real detect | view [--web] | run | check | pluck | cal | set k=… arm=…   # the physical rig, on the Pi
aircam real start | stop | logs                                                # run as a background service
./aircam screen                                                                # laptop: the simulator, full screen
aircam sim detect | view | run <laptop address> | cal | set …                   # Pi: film the simulator
./aircam fit data/sim/sim_…_aligned.csv                                        # fit a simulator run
./aircam offline [--compare]                                                   # pixel-free design tool
```

`aircam --help` and `docs/algorithms.md` describe each.

## Is it real time?

Yes. Every frame (120 a second) is processed on the Pi as it arrives, in about a millisecond, and the speed goes out
every 5 ms. You see it live in the Wind Tunnel Logger against the pitot (what is marked), once a second in the Pi's
terminal, and in `live_compare.py`.
