"""Track the ping pong ball with the Pi camera, and stream the airspeed 200 times a second.

Start it with the fan OFF: for its first second it measures where the ball hangs in still air (the rest position).

    python3 track_ball.py           # stream to the laptop; prints a status line every second (Ctrl+C stops)
    python3 track_ball.py --show    # also show what the camera sees: for setting up, not for scored runs
    python3 track_ball.py --record  # also save every frame's reading on the Pi, for calibrating (below)

In the --show window: click the ball to take its colour, R measures the rest position again, S saves the set-up
as the reference (below), Q quits. SIGUSR1 (session.py's Zero button) measures the rest position again too, in any
mode: `pkill -USR1 -f track_ball`.

The calibration (K, ARM_MM) only holds while the camera stays where it was, at the same focus. So at rest each run
measures the ball's distance from the camera (from its size: distance = FOCAL_PX * 40 mm / its width in pixels)
and its focus (how many pixels wide its edge is), and compares them, with the rest position, to the reference saved
with S. It warns if any of them changed, and it turns pixels into mm with the reference's scale.

Each frame goes through the steps from the course (week 6 lab script 3.2, lectures 6 and 7):
  1. Picamera2 gives a colour frame: 1332x990 at 120 fps, the lab's fastest full-view mode.
  2. find_ball(): Gaussian blur -> HSV -> cv2.inRange keeps the ball's colour -> erode and dilate clean the mask
     -> cv2.findContours -> the biggest blob is the ball -> its centre from cv2.moments. Only a small window round
     the ball is searched each frame; if the ball is lost, a half-size copy of the whole frame (cv2.pyrDown).
  3. speed_from_shift(): how far the ball is from rest, pixels -> mm (the ball is 40 mm across) -> the straw's
     angle -> m/s, from the balance of the wind's push and the pendulum's weight about the hinge.
  4. uncertainty(): the speed's standard uncertainty (1 sigma, m/s), from how much the last half second of readings
     scatter (the ball's flutter and the tracking's noise) and how far the calibration can be off (CAL_REL).
  5. send_at_200hz() sends the latest speed and its uncertainty every 5 ms, as "5.237,0.084" (the format of the
     TAs' pi_serial_cable tutorial, read by Wind Tunnel Logger 1.1.0). The camera gives 120 readings a second and
     the brief asks for 200 lines a second, so each reading is held until the next one arrives (zero-order hold:
     no added delay).

The calibration (K, ARM_MM, MM_PER_PX, the ball's colour, exposure and gain) is in calibration.json beside this
file, not in the code. Change it with:
    python3 track_ball.py --cal                          # show it
    python3 track_ball.py --set k=10.7 note="run 3 fit"  # change it (keys in any case), then commit and git pull
    python3 track_ball.py --calibration other.json       # try another file for one run

Calibrating: --record writes one row per frame to RECORD_DIR (when the frame was taken, where the ball was, its shift
and the speed sent). On the laptop, `./aircam tunnel` records the tunnel's true speed with the Wind Tunnel Logger,
fetches that file, pairs every frame with the true speed and prints the --set line for calibration.json.
Before that, without the tunnel: tap_test.py measures the arm, the swing and the bearings' friction in still air.
"""
import argparse
import collections
import json
import math
import os
import queue
import signal
import statistics
import sys
import threading
import time

import cv2
import numpy as np

# ==================================================================== settings: edit these
# The values marked [calibration.json] are only defaults: calibration.json replaces them (load_calibration below).
# Camera
FRAME_SIZE = (1332, 990)    # the HQ camera's 120 fps mode (week 6 lab, script 3.1)
FPS = 120
EXPOSURE_US = 8000          # [calibration.json] fixed, so the ball's colour stays put; 8000 is the most a 120 fps frame allows
CORR = None                 # [calibration.json] the speed curve: None = off, or [g, a, b] (session.py's Fit curve).
                            # See correct(): it bends the law's speed where the tunnel says it is off (9-10 m/s on
                            # 10 Dec: 10 m/s, always reached on rising speed, read ~1.1 low in both runs)
GAIN = 16.0                 # [calibration.json] higher is brighter but noisier; with a lamp on the ball, lower both

# The ball's colour in HSV (OpenCV's ranges: H 0-179, S 0-255, V 0-255). Click the ball with --show to measure it.
LOWER = (8, 130, 80)        # [calibration.json] the orange ball (10 Dec 2026: H 14-24, S 143-241, V 108-179 on the Pi;
UPPER = (24, 255, 255)      # [calibration.json]  S >= 130 drops a grey room, H <= 24 a yellow wall or window (H 24-28))
# The white ball used until 9 Dec:  LOWER = (0, 0, 95)  and  UPPER = (179, 70, 255)
MIN_AREA = 50               # pixels: a smaller blob is noise, not the ball

# The pendulum: speed = K * sqrt(tan(angle) / (Cd / CD_REF + BETA * cos(angle)))  (speed_from_shift() explains it).
# The values are from the CAD model and the bench notes (9 Dec 2026). Change them with --set (calibration.json):
# (tap_test.py: MM_PER_PX from the arm), then K with the number a tunnel run fits (./aircam fit prints it).
BALL_MM = 40.0              # the ball's diameter, which turns pixels into mm
ARM_MM = 114.0              # [calibration.json] hinge to ball centre (straw tip glued to the ball's surface; 94 if pushed in to its centre)
MOMENT_GMM = 342.8          # the pendulum's weight moment about the hinge, in g*mm: swing it to horizontal, rest the
                            # ball on a 0.01 g scale, reading x ARM_MM (CAD: ball 90 %, hub socket 6 %, straw 3 %)
AIR_DENSITY = 1.204         # kg/m^3 at 20 C, 1013 hPa; on the day: pressure in Pa / (287.05 * temperature in K)
CD_REF = 0.47               # the ball's drag coefficient that K and BETA are quoted at (a sphere at 10 m/s)
BETA = 0.42                 # [calibration.json] drag of the straw (0.34) and the hub's socket (0.08), relative to the ball's at CD_REF
CD_FROM_RE = True           # [calibration.json] follow the sphere's drag curve: Cd 0.39 at 2 m/s rising to 0.47 at 10 m/s
K = math.sqrt(2 * 9.81 * MOMENT_GMM * 1e-6       # [calibration.json] = 9.11 m/s from the CAD values above
              / (AIR_DENSITY * CD_REF * math.pi / 4 * (BALL_MM / 1000) ** 2 * ARM_MM / 1000))
MM_PER_PX = None            # [calibration.json] mm per pixel in the swing's plane, measured (tap_test.py prints it).
                            # None: from the ball's width (40 mm / its width in px), which the colour mask
                            # underestimates when the ball is lit from one side (9 Dec 2026: 0.213, true ~0.15)
REST_FRAMES = 120           # frames averaged for the rest position (1 s)
STILL_MM = 1.0              # the ball must stay within this of its rest while it is measured: near rest a shift of
                            # a few mm already reads ~2 m/s (the law goes as the square root of the angle)

# The uncertainty sent with each speed: sigma = sqrt(scatter^2 + (CAL_REL * speed)^2)
UNC_FRAMES = 60             # the scatter is the standard deviation of the last 60 readings (0.5 s)
CAL_REL = 0.05              # [calibration.json] the calibration's relative error: set it from `aircam fit`'s residual sigma / speed

# Keeping the set-up the same from run to run
FOCAL_PX = 1974.4           # the lens's focal length in pixels, from the week 7 calibration (calibration.py) at
                            # 1332x990: 14 photos, fx 1974.4, fy 1982.3, RMS 0.83 px (3 Dec 2026). The course's
                            # reference for an HQ camera with the 6 mm lens is fx 1986.4.
CAMERA = (FOCAL_PX, 1982.3, 647.0, 496.0)            # fx, fy, cx, cy in px, from the same calibration
DISTORTION = (-0.424, -0.043, 0.0027, -0.0020, 0.0)  # k1, k2, p1, p2, k3 (k3 held at 0, as the course does).
                            # tap_test.py removes the lens's bending with these. Exact values: calibration_data.npz
REFERENCE_FILE = os.path.expanduser("~/track_ball_reference.json")    # saved with S in the --show window
MAX_REST_MOVE_PX = 5        # warn if the ball rests further than this from the reference's rest position,
MAX_SIZE_CHANGE = 0.02      # or looks more than 2 % bigger or smaller (it is closer or further away),
MAX_FOCUS_CHANGE = 0.25     # or its edge is more than 25 % wider or narrower (the focus has changed)
BIG_BALL_PX = 50            # a ball bigger than this radius (camera close) is tracked in a half-size image

# Output, as the Wind Tunnel Logger (1.1.0 or newer) reads it: "speed,uncertainty" in m/s per line
PORT = "/dev/ttyAMA0"       # the Pi's serial pins, to the laptop through the USB-UART adapter
BAUD = 115200
OUTPUT_HZ = 200
RECORD_DIR = os.path.expanduser("~/track_ball_runs")    # --record saves frames_<date>_<time>.csv here
VIDEO_QUALITY = 80          # --record also saves every frame, at half size, as MJPG in video_<...>.avi

# The --show window: every 6th frame (20 fps) at a third of full size. Drawing more makes the camera skip frames.
SHOW_EVERY = 6
PREVIEW_EVERY = 12          # --preview's live picture: every 12th frame (10 fps), ~2 ms each
SHOW_SCALE = 3

# The rig's reference: an AprilTag (family 36h11, number 0) stuck flat on the crossbar near the hinge, in the swing's
# plane (print docs/apriltag-36h11-id0.pdf at 100 %: a 40 mm square). If the camera is nudged, the tag moves in the
# picture as much as the rest position does, so the ball's position is taken relative to the tag: the tag's shift
# since the zero (its centre, from its 4 corners) is taken back off the ball before its shift is measured, so the
# speed sent to the logger is corrected as soon as the tag is seen moved. Shift only: a turn estimated from a 40 mm
# tag is noisy, and ~570 px below it at the ball that noise was ~4 px, 0.8 m/s at rest (11 Dec run 125335). TAG false (Tag: off in the
# console) = the ball against the picture, as before.
TAG = False                 # [calibration.json] follow the tag
TAG_ID = 0                  # the tag's number in the 36h11 family
TAG_MM = 40.0               # [calibration.json] the printed black square's side in mm (measure the print); for the
                            # status line's scale check only, it does not change the speed
TAG_EVERY = 4               # look for the tag every 4th frame (30 a second): ~1 ms each in a window round it
TAG_SEARCH_S = 1.0          # lost: look over the whole picture once a second (~15 ms, one skipped frame)
TAG_HOLD_S = 2.0            # lost for longer than this: say so (the last correction is kept, the speed still sent)
TAG_SMOOTH = 15             # the correction uses the median of the last 15 sightings (0.5 s): on the Pi (11 Dec) a
                            # still tag's centre wandered +-1.5 px between sightings; a bump is followed in ~0.25 s
# ====================================================================

CALIBRATION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calibration.json")
CALIBRATED = ("K", "ARM_MM", "MM_PER_PX", "BETA", "CD_FROM_RE", "CAL_REL", "LOWER", "UPPER", "EXPOSURE_US", "GAIN",
              "CORR", "TAG", "TAG_MM")
calibration = {}            # what load_calibration read, for the status lines


def load_calibration(path=CALIBRATION_FILE):
    """Put calibration.json's values in place of the settings above. Returns what it read."""
    global calibration
    with open(path) as f:
        cal = json.load(f)
    for key in CALIBRATED:
        if key in cal:
            globals()[key] = tuple(cal[key]) if isinstance(cal[key], list) else cal[key]
        elif key == "CORR":
            globals()["CORR"] = None                         # no curve in the file: off
    calibration = dict(cal, file=path)
    return cal


def write_calibration(cal, path=CALIBRATION_FILE):
    """One key per line, so a change is one line in git. Written whole, then swapped in, so a tracker reloading it
    never reads half a file."""
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        f.write("{\n" + ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in cal.items()) + "\n}\n")
    os.replace(tmp, path)


def set_calibration(pairs, path=CALIBRATION_FILE):
    """--set key=value ...: change calibration.json. Keys in any case (Pi Connect drops Shift); a list as
    0,0,95; none clears MM_PER_PX; note="..." says why."""
    with open(path) as f:
        cal = json.load(f)
    for pair in pairs:
        key, sep, text = pair.partition("=")
        name = key.strip().upper()
        if not sep or (name != "NOTE" and name not in CALIBRATED):
            raise SystemExit(f"--set wants key=value with key one of: note, {', '.join(k.lower() for k in CALIBRATED)}"
                             f" (got {pair!r})")
        if name == "NOTE":
            cal["note"] = text
            continue
        text = text.strip()
        try:
            value = None if text.lower() in ("none", "null") else json.loads(
                f"[{text}]" if "," in text and not text.startswith("[") else text.lower())
        except json.JSONDecodeError:
            raise SystemExit(f"--set {key}: {text!r} is not a number, a list (0,0,95), true/false or none")
        cal[name] = value
    cal["updated"] = time.strftime("%Y-%m-%d %H:%M")
    write_calibration(cal, path)
    return cal


def describe_calibration():
    c = calibration
    scale = f"{MM_PER_PX:g} mm/px" if MM_PER_PX else "from the ball's width (MM_PER_PX not measured)"
    return (f"Calibration {os.path.basename(c.get('file', '?'))} ({c.get('updated', '?')}): K {K:g}, ARM_MM {ARM_MM:g}, "
            f"scale {scale}, BETA {BETA:g}, curve {list(CORR) if CORR else 'off'}, colour {LOWER}-{UPPER}, exposure {EXPOSURE_US} us, gain {GAIN:g}, "
            f"tag {'on' if TAG else 'off'}\n"
            f"  note: {c.get('note', '')}")


load_calibration()

KERNEL = np.ones((3, 3), np.uint8)
zero_request = {"now": False}
pick_request = {"now": False}   # set by R in the window or by SIGUSR1 (session.py's Zero button)
latest = {"speed": 0.0, "sent": (0.0, 0.0)}    # the camera loop writes both; send_at_200hz reads "sent", the
                                                # speed and its uncertainty as one pair, so it never sends a mixed one
preview = {"hsv": None}     # the last frame shown in the window, for clicks


def find_ball(bgr):
    """Return the ball's centre and radius in pixels, (x, y, r), or None if it is not in the image."""
    blur = cv2.GaussianBlur(bgr, (5, 5), 0)                  # smooth away pixel noise (lecture 7)
    hsv = cv2.cvtColor(blur, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(LOWER, np.uint8), np.array(UPPER, np.uint8))   # the ball's colour -> 255
    mask = cv2.erode(mask, KERNEL)                           # remove specks
    mask = cv2.dilate(mask, KERNEL)                          # grow the ball back to its size
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    blob = max(contours, key=cv2.contourArea)                # the biggest patch of the colour
    area = cv2.contourArea(blob)
    if area < MIN_AREA:
        return None
    m = cv2.moments(blob)
    return m["m10"] / m["m00"], m["m01"] / m["m00"], math.sqrt(area / math.pi)


def tag_finder():
    """A function gray -> the AprilTag's 4 corners (4x2 array, px) or None; None if this OpenCV has no aruco.
    OpenCV 4.6 (the Pi's Bookworm) has the old detectMarkers call, 4.7+ the ArucoDetector class."""
    aruco = getattr(cv2, "aruco", None)
    if aruco is None:
        return None
    family = aruco.getPredefinedDictionary(aruco.DICT_APRILTAG_36h11)
    params = (aruco.DetectorParameters_create() if hasattr(aruco, "DetectorParameters_create")    # 4.6: the plain
              else aruco.DetectorParameters())                                                    # class segfaults
    params.cornerRefinementMethod = aruco.CORNER_REFINE_SUBPIX       # corners to ~0.1 px
    if hasattr(aruco, "ArucoDetector"):
        detector = aruco.ArucoDetector(family, params)
        detect = detector.detectMarkers
    else:
        def detect(gray):
            return aruco.detectMarkers(gray, family, parameters=params)

    def find(gray):
        corners, ids, _ = detect(gray)
        if ids is None:
            return None
        for c, i in zip(corners, ids.ravel()):
            if int(i) == TAG_ID:
                return c.reshape(4, 2).astype(np.float64)
        return None
    return find


class TagFollower:
    """The tag on the rig, as the reference the ball is measured against. At the zero it notes where the tag's
    centre is; afterwards, wherever the camera has moved, `to_ref` moves a point in the picture back by the tag's
    shift since the zero (the median of the last sightings). Shift only, not turn or zoom: see TAG above."""

    def __init__(self):
        self.find = tag_finder()
        self.ref = None                 # the corners at the zero
        self.corners = None             # the corners last seen
        self.recent = collections.deque(maxlen=TAG_SMOOTH)     # the last sightings, for the median
        self.d = None                   # the tag's centre at the zero minus now (px), None = no correction
        self.seen = self.searched = 0.0

    def reset(self):
        """The zero is being measured again: the tag's position then becomes the new reference."""
        self.ref, self.d = None, None
        self.recent.clear()

    def update(self, frame, n, now):
        """Look for the tag (every TAG_EVERY frames, in a window round it; lost: the whole picture once a second)."""
        if self.find is None or n % TAG_EVERY:
            return
        h, w = frame.shape[:2]
        if self.corners is not None and now - self.seen < TAG_SEARCH_S:
            side = np.ptp(self.corners[:, 0]) + np.ptp(self.corners[:, 1])
            x0, y0 = (np.maximum(self.corners.min(0) - side, 0)).astype(int)
            x1, y1 = (self.corners.max(0) + side).astype(int)
            x1, y1 = min(x1, w), min(y1, h)
        elif now - self.searched >= TAG_SEARCH_S:
            x0, y0, x1, y1 = 0, 0, w, h
            self.searched = now
        else:
            return
        gray = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
        c = self.find(gray)
        if c is None:
            return
        self.corners, self.seen = c + (x0, y0), now
        self.recent.append(self.corners)
        steady = np.median(np.array(self.recent), axis=0)    # each corner's median over the last sightings
        if self.ref is None:
            if len(self.recent) < min(5, TAG_SMOOTH):            # the reference from several sightings, not one
                return
            self.ref = steady.copy()
        self.d = self.ref.mean(0) - steady.mean(0)

    def to_ref(self, x, y):
        if self.d is None:
            return x, y
        return x + float(self.d[0]), y + float(self.d[1])

    def moved(self):
        """How far the tag's centre has moved since the zero, (dx, dy) px, or None."""
        if self.ref is None or self.corners is None:
            return None
        d = np.median(np.array(self.recent), axis=0).mean(0) - self.ref.mean(0)
        return float(d[0]), float(d[1])

    def state(self, now):
        """For the status line: 'tag following, moved 0.3 px, 0.271 mm/px', 'tag lost 3 s (holding)', ..."""
        if self.find is None:
            return "tag: NO ARUCO in this OpenCV (not followed)"
        if self.corners is None:
            return "tag NOT FOUND (not followed)"
        if self.ref is None:
            return "tag found, waiting for the zero"
        lost = now - self.seen
        d = self.moved()
        side = np.mean(np.hypot(*(self.corners - np.roll(self.corners, 1, 0)).T))
        text = f"tag following, moved {math.hypot(*d):.1f} px ({d[0]:+.1f}, {d[1]:+.1f}), {TAG_MM / side:.4f} mm/px"
        return text if lost < TAG_HOLD_S else f"tag LOST {lost:.0f} s (holding its last correction)"


def edge_width(bgr, ball):
    """How many pixels wide the ball's edge is: about 2 in focus, more when blurred. It compares the steepest
    brightness change across the edge (the image derivative, lecture 7) with the whole step from ball to
    background, so it measures focus whatever the lighting."""
    x, y, r = ball
    half = int(1.7 * r) + 3
    x0, y0 = max(int(x) - half, 0), max(int(y) - half, 0)
    gray = cv2.cvtColor(bgr[y0:int(y) + half, x0:int(x) + half], cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0).astype(np.float32)
    slope = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)) / 8   # per pixel
    yy, xx = np.mgrid[0:gray.shape[0], 0:gray.shape[1]]
    d = np.hypot(xx + x0 - x, yy + y0 - y)                   # each pixel's distance from the ball's centre
    step = np.median(gray[d < 0.6 * r]) - np.median(gray[(d > 1.3 * r) & (d < 1.7 * r)])
    steepest = np.percentile(slope[np.abs(d - r) < 3], 90)
    return abs(float(step)) / max(float(steepest), 1e-6)


def distance_mm(radius_px):
    """How far the ball is from the camera, from how big it looks (the pinhole camera of the week 7 calibration)."""
    return FOCAL_PX * BALL_MM / (2 * radius_px)


def check_setup(now):
    """Compare this run's set-up with the saved reference and say what changed. Returns the reference, or None."""
    if not os.path.exists(REFERENCE_FILE):
        print("  No reference saved yet: once the camera is fixed and focused, press S in the --show window.")
        return None
    with open(REFERENCE_FILE) as f:
        ref = json.load(f)
    moved = math.dist(now["rest_px"], ref["rest_px"])
    size = now["ball_px"] / ref["ball_px"] - 1
    focus = now["edge_px"] / ref["edge_px"] - 1
    problems = []
    if moved > MAX_REST_MOVE_PX:
        problems.append(f"the ball rests {moved:.0f} px from where it did: the camera or the rig has moved")
    if abs(size) > MAX_SIZE_CHANGE:
        problems.append(f"the ball looks {abs(100 * size):.1f} % {'bigger' if size > 0 else 'smaller'}: it is "
                        f"{now['distance_mm']:.0f} mm from the camera, not {ref['distance_mm']:.0f} mm")
    if abs(focus) > MAX_FOCUS_CHANGE:
        problems.append(f"the ball's edge is {now['edge_px']:.1f} px wide, not {ref['edge_px']:.1f} px: "
                        f"the focus has changed")
    if (now["exposure_us"], now["gain"]) != (ref["exposure_us"], ref["gain"]):
        problems.append(f"the camera is at {now['exposure_us']} us and gain {now['gain']}, not "
                        f"{ref['exposure_us']} us and gain {ref['gain']}")
    if problems:
        print(f"  SET-UP CHANGED since the reference of {ref['saved']}:")
        for p in problems:
            print(f"   - {p}")
        print("  Put it back, or save a new reference (S) and calibrate again (K, MM_PER_PX: README, Calibration).")
    else:
        print(f"  Set-up matches the reference of {ref['saved']}: same place, distance, focus and camera settings.")
    return ref


def new_file(path):
    """Open a new file for writing, never over an old one: if the name is taken, name_2, name_3, ..."""
    stem, ext = os.path.splitext(path)
    for n in range(1, 1000):
        try:
            return open(path if n == 1 else f"{stem}_{n}{ext}", "x")
        except FileExistsError:
            continue
    raise OSError(f"no free name for {path}")


def protect(*paths):
    """A finished recording becomes read-only, so no program can write over it by mistake."""
    for p in paths:
        try:
            os.chmod(p, 0o444)
        except OSError:
            pass


def save_reference(now):
    ref = dict(now, saved=time.strftime("%Y-%m-%d %H:%M"))
    os.makedirs(RECORD_DIR, exist_ok=True)
    with open(os.path.join(RECORD_DIR, "reference_history.jsonl"), "a") as f:     # every reference ever saved
        f.write(json.dumps(ref) + "\n")
    tmp = REFERENCE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(ref, f, indent=2)
    os.replace(tmp, REFERENCE_FILE)
    print(f"Saved the reference to {REFERENCE_FILE}: ball {ref['ball_px']} px across, {ref['distance_mm']} mm "
          f"away, edge {ref['edge_px']} px. From now on every run is checked against it.")
    return ref


def frame_time(sensor_timestamp_ns):
    """When a frame was taken, as the time of day in seconds (time.time()), so the laptop can pair it with the
    tunnel's readings. The camera stamps the end of the exposure on the clock that counts from boot; this gives the
    middle of the exposure on the clock that tells the time."""
    since_boot = time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))   # BOOTTIME on the Pi
    return time.time() - since_boot + sensor_timestamp_ns / 1e9 - EXPOSURE_US / 2e6


def start_recording(setup, mm_per_px, file=None):
    """Open this run's frames file (or carry on in `file`) and note the settings the rows were made with: the
    calibration fit needs the law (K, ARM_MM, BETA, the drag curve) the speeds were sent with."""
    if file is None:
        os.makedirs(RECORD_DIR, exist_ok=True)
        file = new_file(os.path.join(RECORD_DIR, time.strftime("frames_%Y%m%d_%H%M%S.csv")))
        file.write("time_epoch,x_px,y_px,r_px,shift_mm,speed_mps,uncertainty_mps,x_raw_px,y_raw_px,tag_dx_px,tag_dy_px\n")
        print(f"Recording every frame to {file.name}")
    file.write(f"# track_ball K={K} ARM_MM={ARM_MM} BETA={BETA} CD_REF={CD_REF} CD_RE={int(CD_FROM_RE)} "
               f"BALL_MM={BALL_MM} mm_per_px={mm_per_px:.5f} MM_PER_PX_SET={int(bool(MM_PER_PX))} "
               f"rest_x={setup['rest_px'][0]} rest_y={setup['rest_px'][1]} ball_px={setup['ball_px']} "
               f"fps={FPS} exposure_us={EXPOSURE_US} gain={GAIN} TAG={int(bool(TAG))} TAG_MM={TAG_MM} "
               f"curve:{','.join(f'{c:g}' for c in CORR) if CORR else 'off'}\n")    # no "=": the fit's readers
                                                                                  # take every key=value as a number
    return file


class VideoRecorder:
    """--record also saves the camera's view: every frame at half size, as MJPG in video_<date>_<time>.avi beside
    the frames file, with video_<date>_<time>.csv giving each video frame's time (the frames file's clock). A thread
    encodes them, so the tracking never waits; if it falls behind, frames are dropped and counted (status line)."""

    def __init__(self, path):
        self.path, self.dropped, self.written = path, 0, 0
        self.queue = queue.Queue(maxsize=240)              # 2 s of half-size frames, ~240 MB at most
        self.times = new_file(path[:-4] + ".csv")
        self.times.write("frame,time_epoch\n")
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        print(f"Recording the video to {path}")

    def add(self, small, t):
        try:
            self.queue.put_nowait((small, t))
        except queue.Full:
            self.dropped += 1

    def _run(self):
        writer = None
        while (item := self.queue.get()) is not None:
            small, t = item
            if writer is None:
                h, w = small.shape[:2]
                writer = cv2.VideoWriter(self.path, cv2.VideoWriter_fourcc(*"MJPG"), FPS, (w, h))
                writer.set(cv2.VIDEOWRITER_PROP_QUALITY, VIDEO_QUALITY)
                if not writer.isOpened():
                    print(f"VIDEO NOT SAVED: cannot open {self.path}")
            writer.write(small)
            self.times.write(f"{self.written},{t:.6f}\n")
            self.written += 1
            if self.written % FPS == 0:
                self.times.flush()
        if writer is not None:
            writer.release()
        self.times.close()

    def close(self):
        self.queue.put(None)
        self.thread.join()
        print(f"Saved {self.path}: {self.written} frames, {self.dropped} dropped")


def frame_row(t, ball, shift_mm, speed, sigma=0.0, at=None, tag_moved=None):
    """One line of the frames file. x_px, y_px: the ball where the shift was measured, i.e. moved back by the tag's
    correction (`at`; the picture's own position without the tag); x_raw_px, y_raw_px: where it was in the picture;
    tag_dx_px, tag_dy_px: how far the tag had moved since the zero (empty: tag off or not seen). With the ball lost,
    only the time and the (held) speed and uncertainty are filled in."""
    tag = "" if tag_moved is None else f"{tag_moved[0]:.2f},{tag_moved[1]:.2f}"
    if ball is None:
        return f"{t:.6f},,,,,{speed:.3f},{sigma:.3f},,,{tag or ','}\n"
    x, y = at or ball[:2]
    return (f"{t:.6f},{x:.2f},{y:.2f},{ball[2]:.2f},{shift_mm:.3f},{speed:.3f},{sigma:.3f},"
            f"{ball[0]:.2f},{ball[1]:.2f},{tag or ','}\n")


def drag_coefficient(speed):
    """The ball's drag coefficient at this airspeed: the standard drag curve of a smooth sphere (Clift and Gauvin's
    fit), which depends on the Reynolds number, speed x diameter / the air's viscosity (1.516e-5 m^2/s at 20 C)."""
    re = max(speed * BALL_MM / 1000 / 1.516e-5, 1.0)
    return 24 / re * (1 + 0.15 * re ** 0.687) + 0.42 / (1 + 42500 * re ** -1.16)


def speed_from_shift(shift_mm):
    """Airspeed (m/s) from how far the ball has moved from rest (mm).

    A ball on an arm of ARM_MM that turns by an angle moves 2 * ARM_MM * sin(angle / 2) in a straight line, which
    gives the angle from the shift. About the hinge, the wind's push balances the pendulum's weight:
        weight:  MOMENT * g * sin(angle)
        ball:    1/2 rho v^2 * Cd * A * ARM * cos(angle)         (drag along the flow, at the ball's height)
        straw:   1/2 rho v^2 * (its drag) * cos(angle)^2         (only the flow across the straw pushes on it)
    Dividing through: speed = K * sqrt(tan(angle) / (Cd / CD_REF + BETA * cos(angle))). With BETA = 0 and a fixed
    Cd this is the bare ball's speed = K * sqrt(tan(angle)). Cd depends on the speed, so it is solved in a few
    passes, starting from CD_REF."""
    s = min(shift_mm / (2 * ARM_MM), math.sin(math.radians(40)))     # stop at 80 degrees
    angle = 2 * math.asin(s)
    tan, cos = math.tan(angle), math.cos(angle)
    speed = K * math.sqrt(tan / (1 + BETA * cos))
    for _ in range(5 if CD_FROM_RE else 0):
        speed = K * math.sqrt(tan / (drag_coefficient(speed) / CD_REF + BETA * cos))
    return correct(speed)


CORR_MID, CORR_LO, CORR_HI = 6.0, 2.0, 11.0


def correct(speed, corr=...):
    """The speed curve: speed * (g + a*x + b*x^2), x = speed - 6 m/s, x held at 2..11 m/s so the curve never runs
    away outside the tunnel's range. 0 stays 0 (a still ball reads 0). corr None (or CORR None): unchanged. Works on
    a number or a numpy array."""
    c = CORR if corr is ... else corr
    if not c:
        return speed
    g, a, b = c
    x = np.clip(speed, CORR_LO, CORR_HI) - CORR_MID
    out = speed * (g + a * x + b * x * x)
    return float(out) if np.ndim(out) == 0 else out


def uncertainty(recent, speed):
    """The speed's standard uncertainty (1 sigma, m/s). Two parts, independent, so they add in quadrature:
    - the scatter of the recent readings (their standard deviation): the ball fluttering in the flow and the
      tracking's pixel noise, which is how far one reading can be from the mean airspeed;
    - the calibration: K and ARM_MM are fitted from tunnel runs, and are good to about CAL_REL of the speed."""
    scatter = statistics.pstdev(recent) if len(recent) > 1 else 0.0
    return math.hypot(scatter, CAL_REL * speed)


def line(speed, sigma):
    """One line for the logger: the speed and its uncertainty in m/s, 3 decimals each, no spaces. The logger
    (1.1.0) counts a line as bad if the uncertainty is negative or nan, so a non-finite value is sent as 0."""
    speed = speed if math.isfinite(speed) else 0.0
    sigma = sigma if math.isfinite(sigma) and sigma > 0 else 0.0
    return f"{speed:.3f},{sigma:.3f}\n".encode()


def send_at_200hz(port):
    """Write the latest speed and its uncertainty to the serial port OUTPUT_HZ times a second, on a fixed
    schedule."""
    period = 1.0 / OUTPUT_HZ
    next_time = time.perf_counter()
    while True:
        try:
            port.write(line(*latest["sent"]))
        except Exception:                                    # a full buffer or a loose cable must not stop it
            pass
        next_time += period
        time.sleep(max(0.0, next_time - time.perf_counter()))


def open_port():
    try:
        import serial
        return serial.Serial(PORT, BAUD, write_timeout=0.05)
    except Exception as e:
        print(f"NOT STREAMING: cannot open {PORT} ({e}). Tracking anyway.")
        return None


def on_click(event, x, y, flags, param):
    """Click the ball in the --show window to take its colour from the pixels under the mouse."""
    global LOWER, UPPER
    hsv = preview["hsv"]
    if event != cv2.EVENT_LBUTTONDOWN or hsv is None or x >= hsv.shape[1]:
        return
    patch = hsv[max(y - 2, 0):y + 3, max(x - 2, 0):x + 3].reshape(-1, 3)
    LOWER, UPPER = colour_range(*(int(c) for c in np.median(patch, axis=0)), "Clicked")


def colour_range(h, s, v, what):
    """The LOWER, UPPER range for a ball of this HSV colour."""
    if s < 60:      # white or grey: keep what is bright, whatever its hue
        lower, upper = (0, 0, max(v - 60, 0)), (179, 70, 255)
    else:           # coloured: keep this hue, +-10. Saturation at least 100: a click on the ball's shaded side
                    # once gave S 122, and S >= 42 let the whole room in (10 Dec 2026)
        lower, upper = (max(h - 10, 0), max(s - 80, 100), max(v - 80, 40)), (min(h + 10, 179), 255, 255)
    print(f"{what} HSV ({h}, {s}, {v}). Now LOWER = {lower}, UPPER = {upper}. To keep them:\n"
          f"  python3 track_ball.py --set lower={','.join(map(str, lower))} upper={','.join(map(str, upper))}")
    return lower, upper


def pick_ball(frame, path):
    """session.py's page: the ball was clicked in the picture. Take its colour there and look for it there.
    Returns (x, y) in frame pixels, or None."""
    global LOWER, UPPER
    try:
        with open(path) as f:
            p = json.load(f)
        x, y = int(p["fx"] * frame.shape[1]), int(p["fy"] * frame.shape[0])
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"  pick not read: {e}")
        return None
    patch = cv2.cvtColor(frame[max(y - 4, 0):y + 5, max(x - 4, 0):x + 5], cv2.COLOR_BGR2HSV).reshape(-1, 3)
    if not len(patch):
        return None
    LOWER, UPPER = colour_range(*(int(c) for c in np.median(patch, axis=0)), f"Picked the ball at ({x}, {y}) px:")
    return x, y


def draw(frame, ball, rest, box, lines):
    """Show the frame (with the tracking drawn on it) beside the colour mask."""
    cv2.imshow("track_ball", annotate(frame, ball, rest, box, lines))


def save_preview(path, frame, ball, rest, box, lines):
    """The same picture as the --show window, as a JPEG for session.py's page (written whole, then swapped in, so
    the page never reads half a file)."""
    tmp = path + ".tmp.jpg"
    cv2.imwrite(tmp, annotate(frame, ball, rest, box, lines), [cv2.IMWRITE_JPEG_QUALITY, 70])
    os.replace(tmp, path)


def annotate(frame, ball, rest, box, lines):
    """The frame at a third of its size with the tracking drawn on it, beside the colour mask."""
    small = cv2.resize(frame, (frame.shape[1] // SHOW_SCALE, frame.shape[0] // SHOW_SCALE))
    preview["hsv"] = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(preview["hsv"], np.array(LOWER, np.uint8), np.array(UPPER, np.uint8))

    def p(x, y):
        return int(x / SHOW_SCALE), int(y / SHOW_SCALE)

    cv2.rectangle(small, p(box[0], box[1]), p(box[2], box[3]), (0, 255, 255), 1)          # yellow: searched here
    if rest:
        cv2.drawMarker(small, p(rest[0], rest[1]), (255, 0, 0), cv2.MARKER_CROSS, 14, 2)   # blue: rest
    if ball:
        cv2.circle(small, p(ball[0], ball[1]), max(int(ball[2] / SHOW_SCALE), 2), (0, 255, 0), 2)  # green: ball
        if rest:
            cv2.line(small, p(rest[0], rest[1]), p(ball[0], ball[1]), (0, 255, 0), 1)
    if TAG and preview.get("tag") is not None:                                            # magenta: the tag
        cv2.polylines(small, [(preview["tag"] / SHOW_SCALE).astype(np.int32)], True, (255, 0, 255), 2)
    for i, text in enumerate(lines):
        cv2.putText(small, text, (10, 25 + 25 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
    return np.hstack([small, cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)])


def main():
    parser = argparse.ArgumentParser(description="Track the ball and stream the airspeed at 200 Hz.")
    parser.add_argument("--show", action="store_true", help="show the camera, the colour mask and the tracking")
    parser.add_argument("--record", action="store_true", help=f"save every frame's reading in {RECORD_DIR}")
    parser.add_argument("--no-video", action="store_true", help="with --record, save the frames file only, no video "
                        "(the demo: the video costs CPU and drops frames)")
    parser.add_argument("--live", action="store_true", help="with --preview, the live picture all the time (set-up)")
    parser.add_argument("--preview", metavar="JPEG", help="save the tracking picture here: once when the rest is "
                        "measured (JPEG with _lock), and live at 10 fps while the file JPEG.on exists")
    parser.add_argument("--cal", action="store_true", help="print the calibration and stop")
    parser.add_argument("--set", nargs="+", metavar="KEY=VALUE", help="change calibration.json and stop, e.g. "
                        "--set k=10.7 arm_mm=114 mm_per_px=0.155 note=\"run 3 fit\"")
    parser.add_argument("--calibration", default=CALIBRATION_FILE, help="a calibration file other than "
                        "calibration.json, for this run (or with --set, to change)")
    args = parser.parse_args()
    if args.set:
        old = load_calibration(args.calibration)
        new = set_calibration(args.set, args.calibration)
        load_calibration(args.calibration)
        for key in new:
            if key != "updated" and old.get(key) != new[key]:
                print(f"  {key}: {old.get(key)} -> {new[key]}")
        print(describe_calibration())
        print("Keep it for the team: git commit -am \"Calibrate: ...\" && git push   (and git pull on the Pi)")
        return
    load_calibration(args.calibration)
    print(describe_calibration())
    if args.cal:
        return
    cal_mtime = os.path.getmtime(args.calibration)     # a change to the file is picked up within a second
    sys.stdout.reconfigure(line_buffering=True)             # status lines appear at once, even in a log file
    def stop(*_):                                            # pkill or a closed terminal stops it as Ctrl+C does,
        raise KeyboardInterrupt                              # so the video and the frames file are closed properly
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    signal.signal(signal.SIGUSR1, lambda *_: zero_request.update(now=True))   # Zero: measure the rest again

    from picamera2 import Picamera2                          # only on the Pi
    cam = Picamera2()
    frame_us = int(1_000_000 / FPS)
    cam.configure(cam.create_video_configuration(
        main={"size": FRAME_SIZE, "format": "RGB888"},       # B, G, R order, as OpenCV expects
        sensor={"output_size": FRAME_SIZE, "bit_depth": 10},  # the 10-bit mode is the 120 fps one
        controls={"FrameDurationLimits": (frame_us, frame_us), "AeEnable": False,
                  "ExposureTime": EXPOSURE_US, "AnalogueGain": GAIN,
                  "NoiseReductionMode": 0}))                 # off: otherwise each frame is blended with the last
    cam.start()

    port = open_port()
    if port:
        threading.Thread(target=send_at_200hz, args=(port,), daemon=True).start()
        print(f"Streaming speed,uncertainty to {PORT} at {OUTPUT_HZ} lines a second (Wind Tunnel Logger 1.1.0+).")
    if args.show:
        cv2.namedWindow("track_ball")
        cv2.setMouseCallback("track_ball", on_click)

    ball = rest = setup = frames_file = video = None
    lock_shot, live_preview = False, bool(args.preview) and (args.live or os.path.exists(f"{args.preview}.on"))
    signal.signal(signal.SIGUSR2, lambda *_: pick_request.update(now=True))  # the page: the ball was clicked
    rest_samples, rest_edges, mm_per_px, shift_mm, size_pct = [], [], 0.0, 0.0, 0.0
    last_ts, n, found, skipped, proc_ms, speeds = None, 0, 0, 0, [], []
    recent, sigma = collections.deque(maxlen=UNC_FRAMES), 0.0     # the last readings, for the uncertainty
    t_status = time.time()
    at, (tag, tag_was) = None, (TagFollower(), TAG)                     # the rig's reference (TAG in calibration.json)
    if TAG:
        print("Tag on: the ball is measured against the AprilTag on the rig." if tag.find else
              "Tag on, but this OpenCV has no aruco: NOT followed (sudo apt install python3-opencv).")
    print("Measuring the rest position: keep the fan off.")
    try:
        while True:
            request = cam.capture_request()
            frame = request.make_array("main")
            ts = request.get_metadata()["SensorTimestamp"]   # when the frame was taken, in ns
            request.release()
            if last_ts is not None:                          # a gap of more than one frame time = skipped frames
                skipped += max(round((ts - last_ts) * FPS / 1e9) - 1, 0)
            last_ts = ts

            start = time.perf_counter()
            box = (0, 0, frame.shape[1], frame.shape[0])
            if ball is None:
                # Lost: look in a half-size copy (lecture 7's image pyramid). The whole frame at full size takes
                # ~10 ms on the Pi 5, more than the 8.3 ms between frames; half size takes a quarter of that.
                rough = find_ball(cv2.pyrDown(frame))
                ball = None if rough is None else (2 * rough[0], 2 * rough[1], 2 * rough[2])
            if ball is not None:
                # Look closely round where the ball was: ~0.4 ms on the Pi 5. A big ball (the camera is close) is
                # searched in a half-size copy: still plenty of pixels for its centre, and 4x faster.
                half = int(3 * ball[2]) + 20
                box = (max(int(ball[0]) - half, 0), max(int(ball[1]) - half, 0),
                       int(ball[0]) + half, int(ball[1]) + half)
                crop = frame[box[1]:box[3], box[0]:box[2]]
                k = 2 if ball[2] > BIG_BALL_PX else 1
                hit = find_ball(cv2.pyrDown(crop) if k == 2 else crop)
                ball = None if hit is None else (k * hit[0] + box[0], k * hit[1] + box[1], k * hit[2])

            if TAG:
                tag.update(frame, n, time.time())
                preview["tag"] = tag.corners
            tracking = rest is not None
            if ball and not tracking:                        # still measuring where the ball rests
                rest_samples.append(ball)
                rest_edges.append(edge_width(frame, ball))
                if len(rest_samples) == REST_FRAMES:
                    rest = tuple(statistics.median(b[i] for b in rest_samples) for i in range(3))
                    lock_shot = True                         # the page's picture of what was locked on
                    setup = {"rest_px": [round(rest[0], 1), round(rest[1], 1)],
                             "ball_px": round(2 * rest[2], 2),
                             "distance_mm": round(distance_mm(rest[2])),
                             "edge_px": round(statistics.median(rest_edges), 2),
                             "exposure_us": EXPOSURE_US, "gain": GAIN, "focal_px": FOCAL_PX}
                    print(f"Rest position: ({rest[0]:.1f}, {rest[1]:.1f}) px. The ball is {setup['ball_px']} px "
                          f"across, {setup['distance_mm']} mm from the camera; its edge is {setup['edge_px']} px "
                          f"wide (smaller = sharper).")
                    ref = check_setup(setup)
                    if MM_PER_PX:                    # measured (tap_test.py): the same for every run
                        mm_per_px = MM_PER_PX
                        print(f"  1 px = {mm_per_px:.4f} mm (calibration.json's MM_PER_PX). Tracking.")
                    else:
                        # The reference's scale, not this run's: the ball's measured width wobbles with the
                        # lighting, and K was fitted with the reference's. A move is caught by check_setup.
                        mm_per_px = BALL_MM / (ref or setup)["ball_px"]
                        print(f"  1 px = {mm_per_px:.3f} mm ({'the reference' if ref else 'this run'}'s ball width: "
                              f"approximate, measure MM_PER_PX with tap_test.py). Tracking.")
                    moved_mm = max(math.hypot(b[0] - rest[0], b[1] - rest[1]) for b in rest_samples) * mm_per_px
                    if moved_mm > STILL_MM:
                        print(f"  NOT STILL: the ball moved {moved_mm:.1f} mm while the rest was measured, so the "
                              f"zero is off. With the fan off and the ball still, zero again (R, or Zero).")
                    else:
                        print(f"  Zeroed: the ball stayed within {moved_mm:.1f} mm while the rest was measured.")
                    if args.record:
                        frames_file = start_recording(setup, mm_per_px, frames_file)
                        if video is None and not args.no_video:
                            video = VideoRecorder(frames_file.name.replace("frames_", "video_")[:-4] + ".avi")
            elif ball:
                at = tag.to_ref(ball[0], ball[1]) if TAG else None    # the ball as if the camera hadn't moved
                bx, by = at or ball[:2]
                shift_mm = math.hypot(bx - rest[0], by - rest[1]) * mm_per_px
                size_pct = 100 * (ball[2] / rest[2] - 1)     # should stay ~0 across the swing (camera square on)
                latest["speed"] = speed_from_shift(shift_mm)
                recent.append(latest["speed"])
                sigma = uncertainty(recent, latest["speed"])
                latest["sent"] = (latest["speed"], sigma)        # one assignment: the sender sees both or neither
            # When the ball is lost, the last speed and its uncertainty are held.
            if frames_file and tracking:
                frames_file.write(frame_row(frame_time(ts), ball, shift_mm, latest["speed"], sigma,
                                            at if ball and TAG else None, tag.moved() if TAG else None))
            if video and tracking:
                video.add(cv2.pyrDown(frame), frame_time(ts))
            proc_ms.append((time.perf_counter() - start) * 1000)
            n += 1
            found += ball is not None
            speeds.append(latest["speed"])

            status = (f"{latest['speed']:5.2f} ± {sigma:4.2f} m/s  shift {shift_mm:5.1f} mm" if rest else "measuring rest")
            if args.show and n % SHOW_EVERY == 0:
                lines = [status]
                if ball:    # live focus and distance, for setting the lens: turn the focus ring for the smallest edge
                    lines.append(f"edge {edge_width(frame, ball):.1f} px  {distance_mm(ball[2]):.0f} mm away")
                draw(frame, ball, rest, box, lines)
                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                if key == ord("r"):
                    zero_request["now"] = True
                if key == ord("s"):
                    if setup is None:
                        print("Wait until the rest position is measured, then press S.")
                    else:
                        ref = save_reference(setup)
                        mm_per_px = MM_PER_PX or BALL_MM / ref["ball_px"]

            if args.preview and ((lock_shot and ball and rest) or ((live_preview or rest is None) and n % PREVIEW_EVERY == 0)):
                text = [status.replace("±", "+-")] + ([f"locked {time.strftime('%H:%M:%S')}"] if lock_shot else [])
                try:
                    save_preview(args.preview[:-4] + "_lock.jpg" if lock_shot else args.preview,
                                 frame, ball, rest, box, text)
                except (OSError, cv2.error) as e:
                    print(f"  preview not saved: {e}")
                lock_shot = False

            if pick_request["now"] and args.preview:         # the page: the ball was clicked: its colour, look there
                pick_request["now"] = False
                at = pick_ball(frame, args.preview + ".pick")
                if at:
                    r = rest[2] if rest else ball[2] if ball else 20
                    ball = (at[0], at[1], r)
                    zero_request["now"] = True               # a new lock: measure the rest again

            if zero_request["now"]:                          # R or the Zero button: measure the rest again
                zero_request["now"] = False
                rest, setup, rest_samples, rest_edges, latest["speed"], shift_mm = None, None, [], [], 0.0, 0.0
                latest["sent"], sigma = (0.0, 0.0), 0.0
                recent.clear()
                tag.reset()                                  # the tag's place now is the new reference
                print("Zero: measuring the rest position again (1 s): keep the fan off and the ball still.")

            dt = time.time() - t_status
            if dt >= 1:
                print(f"{status}  size {size_pct:+4.1f} %  sd {statistics.pstdev(speeds):.2f} m/s | "
                      f"{n / dt:3.0f} frames/s, skipped {skipped}, {statistics.median(proc_ms):.2f} ms each, "
                      f"ball in {100 * found / n:3.0f} %" + (f", video dropped {video.dropped}" if video else "")
                      + f" | {tag.state(time.time()) if TAG else 'tag off'}")
                if found == 0:
                    print("  No ball found: check LOWER and UPPER (run with --show and click the ball).")
                if args.preview:
                    live_preview = args.live or os.path.exists(args.preview + ".on")   # the page's Live switch
                if frames_file:
                    frames_file.flush()                      # so a run that is cut short loses a second at most
                try:
                    changed = os.path.getmtime(args.calibration) != cal_mtime
                except OSError:
                    changed = False
                if changed:                                  # session.py or --set changed it: use it from now on
                    cal_mtime = os.path.getmtime(args.calibration)
                    try:
                        load_calibration(args.calibration)
                    except (OSError, ValueError) as e:
                        print(f"  CALIBRATION NOT RELOADED ({e}): keeping the values in use")
                    else:
                        if rest and MM_PER_PX:
                            mm_per_px = MM_PER_PX
                        if TAG and not tag_was:              # turned on mid-run: the tag's place now is the
                            tag.reset()                      # reference (the camera is assumed not to have moved
                        tag_was = TAG                        # since the zero; Zero again to be sure)
                        print("Calibration reloaded. " + describe_calibration().replace("\n", " "))
                        if frames_file and setup:
                            start_recording(setup, mm_per_px, frames_file)   # a new # track_ball line: the rows
                                                                             # after it use the new values
                t_status, n, found, skipped, proc_ms, speeds = time.time(), 0, 0, 0, [], []
    except KeyboardInterrupt:                                # Ctrl+C
        pass
    if video:
        video.close()
        protect(video.path, video.path[:-4] + ".csv")
    if frames_file:
        frames_file.close()
        protect(frames_file.name)
        print(f"Saved {frames_file.name} (read-only)")
    cam.stop()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
