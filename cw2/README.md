# Contactless Airspeed Sensor (COMP0219, Stage 2)

A ping pong ball hangs on a straw from a hinge between two pillars, and the wind pushes it downstream. The Raspberry
Pi 5's HQ camera watches it side-on, in colour. The Pi turns **how far the ball has moved from where it hangs in still
air** into m/s, and streams one float per line at 200 Hz over 115200 baud.

The design and the numbers behind it are in [`docs/algorithms.md`](docs/algorithms.md). The brief, as requirements,
is in [`docs/brief.md`](docs/brief.md).

## Every command, in the order you use them

Each block says where to type it: **Pi** or **laptop**. The sections further down explain each step.

**1. Once: install**

```bash
# Pi
git clone https://github.com/Harrishayy/COMP0219_Group6.git ~/COMP0219_Group6
cd ~/COMP0219_Group6/cw2 && ./aircam install
sudo reboot                                    # first time only: turns on the serial port
rpicam-hello --list-cameras                    # must list imx477
hostname -I                                    # the Pi's address, for step 3

# laptop
cd cw2 && ./aircam install
ssh-copy-id comp0219@<the Pi's address>        # so step 3 never asks for a password
```

Wiring: the Pi's header pin 8 (TXD) to the USB–UART adapter's RX, pin 6 (GND) to its GND, the adapter into the laptop.

**2. Each session: set up the ball (Pi, fan off)**

```bash
cd ~/COMP0219_Group6 && git pull               # the latest code and calibration
cd cw2/pi
python3 track_ball.py --show                   # the camera, the colour mask and the tracking
```

| In the window | Does |
| --- | --- |
| Click the ball | Takes its colour |
| **R** | Measures the rest position again |
| **S** | Saves this set-up as the reference every later run is checked against |
| **Q** | Quits |

Quit the window before the next step: only one program can use the camera.

**3. Calibrate in the tunnel (laptop, fan off to start)**

```bash
cd cw2
./aircam tunnel comp0219@<the Pi's address>    # the first time
./aircam tunnel                                # after that: the address is remembered
```

It starts the tracker on the Pi, opens the Wind Tunnel Logger (record, save, close the window), fetches the Pi's
frames file and prints the new `K` and `ARM_MM`. Put them in, and send them to the Pi:

```bash
# laptop: edit K and ARM_MM at the top of cw2/pi/track_ball.py, then
git commit -am "Set K and ARM_MM from the tunnel run" && git push

# Pi
cd ~/COMP0219_Group6 && git pull
```

**4. A scored run, and the demo**

```bash
# Pi, fan off
cd ~/COMP0219_Group6/cw2/pi
python3 track_ball.py                          # streams 200 lines a second; Ctrl+C stops

# laptop
pnpm -C ../cw1 logger                          # from cw2/: the Wind Tunnel Logger, runs saved in cw1/data/tunnel/
```

**5. The same pieces by hand**

```bash
# Pi
python3 track_ball.py --record                 # a run that also saves every frame in ~/track_ball_runs/

# laptop, in cw2/
./aircam tunnel --fetch                        # only fetch the Pi's newest frames file into data/tunnel/
./aircam fit ../cw1/data/tunnel/run_…_aligned.csv --frames data/tunnel/frames_….csv    # fit from a frames file
./aircam fit run_A_aligned.csv run_B_aligned.csv --frames data/tunnel/frames_….csv    # two runs fitted together
./aircam fit ../cw1/data/tunnel/run_…_aligned.csv --k 9.11 --arm 114 --beta 0.42 --cd-re   # no frames file: the law the run used
```

**6. Check the code (laptop)**

```bash
cd cw2/pi && SDL_VIDEODRIVER=dummy ../.venv/bin/python -m pytest -q tests
```

## Install once (on the Pi)

```bash
git clone https://github.com/Harrishayy/COMP0219_Group6.git ~/COMP0219_Group6   # or: cd ~/COMP0219_Group6 && git pull
cd ~/COMP0219_Group6/cw2 && ./aircam install    # apt packages, the week 6 venv, the serial port, the service
sudo reboot                              # first time only: turns on the serial port
rpicam-hello --list-cameras              # must list imx477; if not, power off and reseat the camera cable
```

On the laptop, `cd cw2 && ./aircam install` makes `.venv` for the simulator and the fit.

## The simple tracker: `pi/track_ball.py`

One file in the style of the week 6 lab's script 3.2, with its settings at the top: camera, the ball's colour,
the calibration (`K`, `ARM_MM`) and the serial port. It needs only the Pi's apt packages.

```bash
cd cw2/pi                       # in the repo on the Pi
python3 track_ball.py --show    # setting up: click the ball to take its colour; R measures rest again;
                                # S saves the set-up as the reference; Q quits
python3 track_ball.py           # the run: streams to /dev/ttyAMA0 at 200 lines a second; Ctrl+C stops
python3 track_ball.py --record  # the same, and saves every frame's reading in ~/track_ball_runs/ for calibrating
```

Start it with the fan off: it spends its first second measuring where the ball rests. Then, for each frame:

1. **Find the ball:** Gaussian blur, HSV, `cv2.inRange` for the ball's colour, erode and dilate, `cv2.findContours`,
   then the centre of the biggest blob (`cv2.moments`).
   - It searches only a window round the ball.
   - If the ball is lost, it searches a half-size copy of the whole frame (`cv2.pyrDown`).
   - A big ball (radius over 50 px, so the camera is close) is tracked in a half-size copy of the window.
2. **Shift:** the distance from rest in pixels, converted to mm using the ball's size (40 mm): the reference's, once
   one is saved (below).
3. **Speed:** from the balance of the wind's push and the pendulum's weight about the hinge,
   `v = K·√(tan θ / (Cd(v)/0.47 + β·cos θ))`. β (0.42) is the drag of the straw and the hub's socket. `Cd(v)` is the
   smooth sphere's drag curve: 0.39 at 2 m/s, 0.47 at 10 m/s. `K` (9.11 m/s) comes from the weight moment, the air
   density and the arm. All of these start from the CAD notes (9 Dec 2026). The bench replaces them (the tap test,
   below); then `./aircam tunnel` (below) fits `K` and `ARM_MM` from a tunnel run and prints them.
4. **Output:** the latest speed goes out every 5 ms. The camera gives 120 readings a second, so each one is held
   until the next arrives.

Every second it prints a status line:
- the speed, the shift, and the speed's standard deviation over that second;
- the ball's size against its size at rest (it should stay near 0 % across the swing);
- frames per second, skipped frames, and the time per frame;
- how often the ball was found.

Measured on our Pi 5 on 2 Dec 2026, with a bright light standing in for the ball:

| Case | Frames/s | Skipped per second | Time per frame |
| --- | --- | --- | --- |
| Tracking, with the `--show` window over screen sharing | 119–121 | 0–2 | ~1 ms |
| No ball in view, no window | 119 | 1 | 3.4 ms |

The `--show` window costs frames when nothing is tracked (86–98 frames/s), as the lab warns. Leave it off for scored
runs.

### Keep the focus and the distance the same for every run

`K` and `ARM_MM` are fitted on one set-up. They stay right only while the camera keeps the same place, the same
distance from the ball, the same focus and the same exposure. The week 7 calibration says the same of its camera
matrix. So fix them once, then let the tracker check them on every run.

1. **Fix the camera to the plate.** Use its 1/4" tripod thread or its mounting holes, not tape or a clamp. Fix the
   pillars the same way, so the plate sets the distance from camera to ball. Measure that distance and write it in
   [`prototype/README.md`](prototype/README.md).
2. **Square it on.** The camera should look straight across the swing. Swing the ball by hand and watch `size` in
   the status line: it should stay within about ±1 % from rest to full swing. If it grows on one side, the ball
   comes closer there, so turn the camera.
3. **Focus, then lock it.**
   - Run `--show` with the ball at rest. The second line in the window gives the ball's edge width in pixels, and its
     distance.
   - Turn the lens's focus ring until the edge width is smallest (about 2 px when sharp).
   - Tighten the ring's locking screw, and the aperture ring's. Draw a pen line across each ring and the lens body,
     so you can see if one turns.
   - A smaller aperture gives more depth of field, but needs more light.
4. **Measure the focal length** with the week 7 calibration, at the locked focus, in the 1332 × 990 10-bit mode,
   with a board sized for the ball's distance. Follow [`docs/lens-calibration.md`](docs/lens-calibration.md): the
   photo checklist, the numbers to accept, and where the results go. Put its `fx` into `FOCAL_PX`, and its camera
   matrix and distortion into `CAMERA` and `DISTORTION`.
5. **Save the reference:** set the lighting and the colour range first, as the ball's measured width depends on
   them too. Then, with the ball at rest and the rest position measured, press **S**. This writes
   `~/track_ball_reference.json` on the Pi: rest position, ball width (so distance), edge width (so focus), exposure
   and gain.

From then on, every run measures the same things at rest and compares them:

| Check | Warns when |
| --- | --- |
| Rest position | it is more than 5 px from the reference's (the camera or the rig moved) |
| Ball width, so distance | it differs by more than 2 % |
| Edge width, so focus | it differs by more than 25 % |
| Exposure and gain | they differ at all |

It always uses the reference's pixel-to-mm scale, so every run converts exactly as the calibration run did. If it
warns, put the set-up back. If you can't, save a new reference and fit `K` and `ARM_MM` again.

### Measure the pendulum without the tunnel: the tap test

```bash
# Pi, fan off
python3 track_ball.py --record --show   # wait for "Tracking"; tap the ball out to 15-20 degrees, let it ring down
                                        # until still, tap again (3-5 taps), then Q
python3 tap_test.py                     # the newest frames file in ~/track_ball_runs, or give its path
```

It removes the lens's bending (`CAMERA`, `DISTORTION`: the week 7 calibration), then prints:
- **the hinge and the arm**: a least-squares circle through the ball's path. Put the arm in `ARM_MM`.
- **the natural frequency**, and from it the moment of inertia and the equivalent length (a check on `ARM_MM` and
  `MOMENT_GMM`).
- **the damping ratio ζ** and **the bearings' dry friction**: each half swing keeps a fraction of the last, minus a
  fixed step. The step is the dead band: how far from its true angle the ball can stick. It prints what that costs at
  2 and 4 m/s.
- **where the ball settled after each tap**: a spread means it sticks.

Measure the weight moment on the scale (swing the pendulum to horizontal, rest the ball on a 0.01 g scale: reading ×
`ARM_MM` is `MOMENT_GMM`) and the room's air density (`AIR_DENSITY`); `K` follows from them. What only moving air
gives: the ball's real drag coefficient, and the tunnel's speed at the ball's height. That is what the tunnel fit
pins.

### Calibrate it in the tunnel: `./aircam tunnel`

One command on the laptop runs the session. It needs the USB–UART adapter plugged in, and the Pi reachable by ssh
(`hostname -I` on the Pi gives its address; `ssh-copy-id comp0219@<address>` once saves typing the password).

```bash
cd cw2
./aircam tunnel comp0219@<the Pi's address>    # the first time; after that just ./aircam tunnel
```

1. **Fan off.** Press Return: it starts `track_ball.py --record` on the Pi and shows its rest position and its
   set-up check. If a tracker is already running there, it leaves it alone.
2. **The Wind Tunnel Logger opens.** Pick the adapter's port and the tunnel, record the demo protocol
   ([`../cw1/docs/demo-protocol.md`](../cw1/docs/demo-protocol.md)) and save. Record it in the other order too, then
   close the window.
3. **It stops the tracker and fetches the Pi's frames file** into `data/tunnel/`.
4. **It fits `K` and `ARM_MM`** from every run just saved, and prints them with the logger's MSE before and after.
   Put the two numbers in the settings at the top of `pi/track_ball.py`, commit, and `git pull` on the Pi.

What it works from:

| File | From | Holds |
| --- | --- | --- |
| `../cw1/data/tunnel/<run>_aligned.csv`, `_student.csv`, `_vdas.csv` | The logger | The tunnel's true speed, and each line the Pi sent, on the laptop's clock |
| `data/tunnel/frames_<date>_<time>.csv` | `track_ball.py --record` | One row per camera frame (120 a second): when it was taken, where the ball was, its shift in mm, the speed sent. `#` lines give the `K` and `ARM_MM` it ran with |
| `data/tunnel/frames_…_matched.csv` | The fit | Every frame beside the true speed: `shift_mm`, `sent_mps`, `truth_mps` (at that moment, as the logger scores), `truth_matched_mps` (once the tunnel's reading has caught up, as the fit pairs them), `fitted_mps` |

The two clocks need no setting. The speeds in the frames file are the very numbers the logger received, so the fit
slides one along the other until they agree. That puts the frames on the laptop's clock, even if the Pi's clock
is hours out. It prints the difference it found.

No ssh to the Pi? Do the same by hand:

```bash
python3 track_ball.py --record                  # on the Pi, fan off
pnpm -C ../cw1 logger                           # on the laptop: record, save, close
# copy ~/track_ball_runs/frames_….csv off the Pi (a USB stick will do), then:
./aircam fit ../cw1/data/tunnel/run_…_aligned.csv --frames frames_….csv
```

Without the frames file, `./aircam fit <run>_aligned.csv --k 9.11 --arm 114 --beta 0.42 --cd-re` still works, from
the lines the logger received: give it the `K`, `ARM_MM` and `BETA` the run used (and `--cd-re` if `CD_FROM_RE` was
on).

## The physical rig: `aircam real …`

Three steps, in order. Each one refuses to start until the step before it is done.

```bash
aircam real detect      # 1. fan off: finds the ping pong ball and shows it in colour, circled. Confirm it.
aircam real view        # 2. watch it track: the live colour feed with the detection drawn on it
aircam real run         # 3. stream to the laptop's Wind Tunnel Logger; prints the speed once a second
```

1. **Detect.** OpenCV finds round edges (`HoughCircles`), then keeps only those filled by one colour that their
   surroundings do not have. The image shows the ball in green with a focus reading, other candidates in amber,
   and what it turned down in red, with the reason. If the focus reading says soft, turn the lens's focus ring and
   press N until the number is smallest. It stays open until you are happy:

   | Key | Does |
   | --- | --- |
   | **Y** | Saves it |
   | **N** | Tries again with fresh frames. Move the ball, the camera or the light first if it was wrong |
   | **Click** the ball | Takes the circle there, or the blob of one colour under the click if it missed a blurred ball |
   | **Q** | Quits without saving |

   - On the Pi's desktop (or in Pi Connect screen sharing), these are keys and clicks in the window.
   - In a remote shell, it prints an address to open in the laptop's browser and asks in the shell instead: `y`, `n`,
     `q`, or the ball's position as `X,Y` (the image has a grid every 100 px).

   Only a confirmed detection is saved. Rerun detect whenever the camera or the rig is moved.
2. **View.** Add `--web` to watch in the laptop's browser instead of a window.

   | Mark | Meaning |
   | --- | --- |
   | Yellow ring | Where it searched this frame |
   | Green circle | The ball it found. Red means it lost the ball |
   | Blue cross | Where the ball rests; the green line from it to the ball is the reading |
   | Top left | Speed, mm, angle, frame rate, how much of the last second had the ball |
   | Bottom | The last 10 s of speed |

3. **Run.** It sends the speed out of the Pi's serial port through a 3.3 V USB–UART adapter.
   - Wiring: header pin 8 (TXD) goes to the adapter's RX, and pin 6 (GND) to its GND.
   - In the Wind Tunnel Logger, pick the adapter's port.
   - Ctrl+C stops it. `aircam real start` / `aircam real stop` run it as a background service instead, so closing
     the shell doesn't stop it.

Also:
- `aircam real check`: 10 s of tracking, then a report (frames with the ball, noise in mm and m/s, what to fix).
- `aircam real pluck`: how the ball swings and settles.
- `aircam real cal`: shows the calibration file (a demo deliverable).
- `aircam real set k=… arm=…`: changes it.

The calibration file is `~/aircam-real.json`.

## The screen simulation: `aircam screen` + `aircam sim …`

The laptop draws the pendulum and moves it with real physics. The Pi's camera films the screen and runs the same
tracking as the real rig. Its calibration is separate (`~/aircam-sim.json`), so rehearsing never touches the real
rig's. The simulator's rig is hidden and drawn from a seed, so the Pi has to detect the ball and calibrate from
recorded runs, just as in the tunnel.

On the laptop:

```bash
./aircam screen         # full screen; the pendulum on the left, the controls and truth-vs-Pi on the right
```

On the Pi, with its camera on the left of the laptop's screen (keep the side panel out of the frame; turn off True
Tone, Night Shift and auto-brightness):

```bash
aircam sim detect               # 1. wind at 0: find the simulated ball, confirm it
aircam sim view                 # 2. watch it track
aircam sim run <laptop address> # 3. stream to the simulator (the address is on its panel; remembered after)
```

The simulator's side panel shows the **true wind** and the **Pi's estimate** side by side, their difference, the
running MSE and a 20 s chart.

| Button | Key | Does |
| --- | --- | --- |
| DEMO / MANUAL | TAB | DEMO replays Part 1's protocol, with its diagram (full, L2, L1, L2, full, coast, pulses). MANUAL lets you set the speed |
| START / STOP | SPACE | DEMO: play the protocol. MANUAL: record |
| 1 then 2 / 2 then 1 | 1 / 2 | Protocol order (DEMO) |
| full − / + | Up / Down | Full speed (DEMO) |
| 0, 2…10, ±0.5 | 0, 2–9, 1 = 10, Up / Down | Wind speed (MANUAL). It follows with the tunnel's fan lag |
| PLUCK | P | Flick the ball in still air |
| QUIT | Q | Quit (a run in progress is saved first) |

Each run is saved in `cw2/data/sim/` in the logger's format and scored as the logger would.

## Calibrating (either rig)

Record a run that covers 2–10 m/s: the demo protocol in the tunnel with the logger, or DEMO in the simulator. Then,
on the laptop:

```bash
./aircam fit ../cw1/data/tunnel/run_…_aligned.csv --k 8.6 --arm 150   # a tunnel run: k and arm from `aircam real cal`
./aircam fit data/sim/sim_…_aligned.csv                                # a simulator run: it knows the map it ran with
```

It prints the logger's MSE before and after, and the line to type on the Pi, for example
`aircam real set k=6.9 arm=141`. Nothing needs copying off the Pi. Several runs given together are fitted as one.
Then rehearse the demo in both orders. For the simple tracker, use `./aircam tunnel` (above).

## Is it real time?

Yes. Every frame (120 a second) is processed on the Pi as it arrives, in well under a millisecond. The speed goes
out every 5 ms, predicted by a Kalman filter between frames. You see it in these places:
- live in the Wind Tunnel Logger against the pitot (what is marked);
- once a second in the Pi's terminal;
- in `aircam … view`;
- on the simulator's panel.

## Layout

| Path | What it is |
| --- | --- |
| `aircam` | The one command (`install`, `update`, `real …`, `sim …`, `screen`, `fit`, `tunnel`) |
| `pi/aircam/` | The code. Ball detection and tracking (`features.py`), mm to m/s (`models.py`), the filter (`estimator.py`), the runner (`app.py`), the live view (`view.py`), output lines (`stream.py`), the camera (`capture.py`), calibration (`fit.py`), the tunnel session (`tunnel.py`), the screen simulator (`screen.py`, `rig.py`), the offline design tool (`sim.py`, `demo.py`) |
| `pi/tests/` | Tests, including the simulator's drawing filmed through a camera model (`test_e2e.py`) |
| `pi/config.example.json` | The calibration file's shape |
| `prototype/` | The physical rig's notes |

On the laptop: `cd pi && SDL_VIDEODRIVER=dummy ../.venv/bin/python -m pytest -q tests`.
