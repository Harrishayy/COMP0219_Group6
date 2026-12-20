# Contactless airspeed sensor (COMP0219 Coursework 2, Group 6)

A ping pong ball hangs on a straw from a hinge, and the wind pushes it downstream. A Raspberry Pi 5 with the HQ
camera watches it side-on, measures how far the ball has moved from where it hangs in still air, turns that into
airspeed, and streams `speed,uncertainty` in m/s at 200 lines a second (115200 baud) to the Wind Tunnel Logger.

In the assessed demo on 17 Dec 2026 the logger scored run 1 at MSE 0.76 and run 2 at MSE 0.42 (m/s)², over
2–10 m/s, with `K` = 9.0 m/s.

## Files

| Path | What it is |
| --- | --- |
| `pi/track_ball.py` | The sensor: camera → ball position → shift from rest → speed → serial port |
| `pi/calibration.json` | The calibration used in the demo (read by `track_ball.py` at start) |
| `pi/calibrations/` | Earlier calibrations, which the console can switch to |
| `pi/session.py`, `pi/session.html` | The console on the Pi's screen: set up, zero, stream, record, score and fit runs |
| `pi/vdas_log.py` | Reads the tunnel's VDAS pitot box on the Pi's USB, for calibration runs |
| `pi/runfiles.py` | Readers for the recorded files; pairs and scores runs the way the logger does |
| `pi/tap_test.py` | Still-air tap test: arm length in pixels, natural frequency, damping and hinge friction |
| `pi/aircam/` | `models.py` (the calibration law), `fit.py` (fitting `K` to tunnel runs), `demo.py` (the demo protocol and the logger's scoring) |
| `pi/deploy/tunnel-session.desktop` | Opens the console at login on the Pi |
| `pi/tests/` | Tests |
| `analysis/make_figures.py` | Recomputes every figure and number in the report from `data/` |
| `data/Group6/` | The two assessed runs: the logger's files, the Pi's frame-by-frame recording and its calibration |
| `data/calibration_runs/` | The calibration runs of 10, 11 and 16 Dec and the 17 Dec rehearsal. The logger's team name was set to `team4` on 16 Dec and `team6` on 17 Dec; all are our runs |
| `docs/apriltag-36h11-id0.pdf` | The AprilTag for the optional camera-movement correction (`TAG`, off in the demo) |

## Running it

On the Pi (Raspberry Pi OS Bookworm), once:

```bash
sudo apt install python3-picamera2 python3-numpy python3-opencv python3-serial wl-clipboard
echo 'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1781", MODE="0666"' | sudo tee /etc/udev/rules.d/99-vdas.rules  # VDAS box
echo 'dtparam=uart0=on' | sudo tee -a /boot/firmware/config.txt && sudo reboot    # serial on GPIO14/15
```

Wire the Pi's pin 8 (TXD) to the USB–UART adapter's RX and pin 6 to its GND, and plug the adapter into the laptop
running the Wind Tunnel Logger. Then, with the fan off and the ball still:

```bash
cd pi
python3 session.py          # the console, in Chromium at http://localhost:8220 (Final run demo: Set up, Stream to logger)
python3 track_ball.py       # or the tracker alone; --show opens a camera window for setting up
```

The first second measures the ball's rest position. `python3 session.py --fake` runs the console on any computer,
replaying 10 Dec run 1 instead of the camera.

On a laptop, for the tests and the report's numbers (from `cw2/`):

```bash
python3 -m venv .venv && .venv/bin/pip install -r pi/requirements-laptop.txt
cd pi && ../.venv/bin/python -m pytest -q tests && cd ..
.venv/bin/python analysis/make_figures.py     # writes analysis/figures/ and analysis/results/metrics.tex
```

## Calibration

`pi/calibration.json` holds every measured value; the code has only defaults. The keys are `K` (the law's gain),
`ARM_MM` (hinge to ball centre), `MM_PER_PX` (`null`: from the ball's width), `BETA` and `CD_FROM_RE` (straw drag
and the drag curve), `CAL_REL` (the calibration's relative error), the ball's colour range `LOWER`/`UPPER` in HSV,
`EXPOSURE_US`, `GAIN` and `TAG`. Change one with `python3 track_ball.py --set k=9.0 note="..."`, or in the console
(Practice: Fit on a recorded run, then Use K). Each frames file records the values its run used. If the camera is
moved, save a new reference with S in `--show` and calibrate again.

## How it works

Each camera frame (1332 × 990 at 120 fps) goes through the course's OpenCV steps: Gaussian blur, HSV,
`cv2.inRange` on the ball's colour, erode and dilate, `cv2.findContours`, and the centre of the biggest blob from
`cv2.moments`. Only a window round the ball is searched; if the ball is lost, a half-size copy of the whole frame.
Tracking takes about 1 ms a frame on the Pi 5.

The ball's shift from rest gives the straw's angle θ, from shift = 2 · arm · sin(θ/2). In steady air the wind's
push and the pendulum's weight balance about the hinge:

    v = K · √( tan θ / (Cd(v)/0.47 + β · cos θ) )

with β = 0.42 for the straw and hub, Cd(v) from the sphere's drag curve, and `K` fitted to tunnel runs (9.11 m/s
from the CAD model, 9.0 m/s in the demo). The uncertainty sent with each speed combines the scatter of the last
0.5 s of readings with a 5 % calibration error. The camera gives 120 readings a second and the logger expects 200
lines, so each reading is held until the next arrives (zero-order hold, no added delay).
