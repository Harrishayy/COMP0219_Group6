"""Reading and scoring the files a tunnel session writes in ~/track_ball_runs, for live_compare.py and session.py.

    frames_<id>.csv        track_ball.py --record: one row per camera frame; `# track_ball K=… rest_x=…` lines
                           give the calibration and set-up the rows after them were made with
    run_<id>_aligned.csv   vdas_log.py: the tunnel's true speed (VDAS), on the same (Pi) clock

Scoring is the logger's: each tunnel sample is paired with the nearest camera frame within 150 ms, and only tunnel
speeds of 2-10 m/s count.
"""
import bisect
import math
from pathlib import Path

import numpy as np

FRAME_W, FRAME_H = 1332, 990    # track_ball.py's FRAME_SIZE
PAIR_S = 0.150                  # the logger's pairing window
SCORED = (2.0, 10.0)            # tunnel speeds that are scored
HOLD_S = 3.0                    # a hold: the tunnel speed stayed within HOLD_SPREAD for this long
HOLD_SPREAD = 0.3
EDGE_PX = 4                     # the ball touches the image edge if its circle comes this close to it


class Tail:
    """New complete lines of a file that may still be growing."""

    def __init__(self, path):
        self.path = Path(path)
        self.file = open(self.path)
        self.rest = ""

    def lines(self):
        self.rest += self.file.read()
        *done, self.rest = self.rest.split("\n")
        return done


def header_values(line):
    """`# track_ball K=9.1 ARM_MM=114 …` -> {"K": 9.1, "ARM_MM": 114.0, …} (numbers only)."""
    out = {}
    for word in line.split():
        key, sep, value = word.partition("=")
        if sep:
            try:
                out[key] = float(value)
            except ValueError:
                pass
    return out


class Frames:
    """track_ball.py's rows, read as the file grows: time, speed and uncertainty sent, ball centre and radius
    (NaN if lost), and for each row the rest position and mm/px of the `# track_ball` line above it."""

    COLUMNS = ("t", "v", "sigma", "x", "y", "r", "rest_x", "rest_y", "scale")

    def __init__(self, paths):
        self.tails = [Tail(p) for p in paths]
        for c in self.COLUMNS:
            setattr(self, c, [])
        self.settings, self.header = "", {}

    def read(self):
        rows = []
        for tail in self.tails:
            for line in tail.lines():
                if line.startswith("# track_ball"):
                    self.settings, self.header = line[2:], header_values(line)
                elif line[:1].isdigit():
                    c = line.split(",")
                    if len(c) < 7:
                        continue
                    lost = c[1] == ""
                    h = self.header
                    rows.append((float(c[0]), float(c[5]), float(c[6]),
                                 math.nan if lost else float(c[1]), math.nan if lost else float(c[2]),
                                 math.nan if lost else float(c[3]),
                                 h.get("rest_x", math.nan), h.get("rest_y", math.nan), h.get("mm_per_px", math.nan)))
        for row in sorted(rows):        # several files (replay): keep the frames in time order
            for column, value in zip(self.COLUMNS, row):
                getattr(self, column).append(value)
        return len(rows)

    def arrays(self):
        return {c: np.array(getattr(self, c), float) for c in self.COLUMNS}


class Tunnel:
    """vdas_log.py's rows, read as the file grows: time, true speed, raw pressure, and the fan-off zero."""

    def __init__(self, path):
        self.tail = Tail(path)
        self.t, self.v, self.pa_raw, self.zero = [], [], [], math.nan

    def read(self):
        n = 0
        for line in self.tail.lines():
            c = line.split(",")
            if line[:1].isdigit() and len(c) >= 6:
                self.t.append(float(c[0]))
                self.v.append(float(c[1]))
                self.pa_raw.append(float(c[4]))
                self.zero = float(c[4]) - float(c[5])
                n += 1
        return n

    def arrays(self):
        return {"t": np.array(self.t, float), "v": np.array(self.v, float)}


def at_edge(x, y, r):
    return x - r < EDGE_PX or y - r < EDGE_PX or x + r > FRAME_W - EDGE_PX or y + r > FRAME_H - EDGE_PX


def edge_mask(x, y, r):
    """Frames (arrays) where the ball touches the image edge: its centre, and so its speed, is wrong there."""
    with np.errstate(invalid="ignore"):
        return (x - r < EDGE_PX) | (y - r < EDGE_PX) | (x + r > FRAME_W - EDGE_PX) | (y + r > FRAME_H - EDGE_PX)


def nearest_frame(frames, t, upto):
    """Index of the frame nearest t, among the first `upto`, if within PAIR_S; else None."""
    i = bisect.bisect_left(frames.t, t, 0, upto)
    best = min((j for j in (i - 1, i) if 0 <= j < upto), key=lambda j: abs(frames.t[j] - t), default=None)
    return best if best is not None and abs(frames.t[best] - t) <= PAIR_S else None


def stats(errors):
    if not errors:
        return "   n 0"
    n = len(errors)
    bias = sum(errors) / n
    mse = sum(e * e for e in errors) / n
    return f"   n {n:4d}  MSE {mse:5.2f}  bias {bias:+5.2f}  sigma {math.sqrt(max(mse - bias * bias, 0)):4.2f}"


# ---------------------------------------------------------------- whole runs (numpy)

def pair(t_gt, t_frames, max_s=PAIR_S):
    """For each tunnel time, the index of the nearest frame, or -1 if none is within max_s."""
    t_gt, n = np.asarray(t_gt, float), len(t_frames)
    if n == 0:
        return np.full(t_gt.size, -1)
    i = np.searchsorted(t_frames, t_gt)
    lo, hi = np.clip(i - 1, 0, n - 1), np.clip(i, 0, n - 1)
    j = np.where(np.abs(t_frames[lo] - t_gt) <= np.abs(t_frames[hi] - t_gt), lo, hi)
    return np.where(np.abs(t_frames[j] - t_gt) <= max_s, j, -1)


def score(t_gt, v_gt, t_frames, v_frames):
    """The logger's score of these camera speeds against the tunnel: n, MSE, bias, sigma (2-10 m/s)."""
    j = pair(t_gt, t_frames)
    keep = (j >= 0) & (v_gt >= SCORED[0]) & (v_gt <= SCORED[1])
    if not keep.any():
        return {"n": 0, "mse": None, "bias": None, "sigma": None}
    v = v_frames[j[keep]]
    ok = np.isfinite(v)
    e = v[ok] - v_gt[keep][ok]
    if not e.size:
        return {"n": 0, "mse": None, "bias": None, "sigma": None}
    return {"n": int(e.size), "mse": float(np.mean(e * e)), "bias": float(e.mean()), "sigma": float(e.std())}


def shifts(f, mm_per_px=None):
    """Each frame's shift from rest in mm, from its pixels: at mm_per_px, or the scale the run used (its header)."""
    scale = f["scale"] if not mm_per_px else np.full_like(f["x"], float(mm_per_px))
    return np.hypot(f["x"] - f["rest_x"], f["y"] - f["rest_y"]) * scale


def held(v):
    """A lost ball's frames hold the last speed, as the tracker does."""
    ok = np.isfinite(v)
    if not ok.any():
        return v
    idx = np.where(ok, np.arange(v.size), 0)
    np.maximum.accumulate(idx, out=idx)
    out = v[idx]
    out[: int(np.argmax(ok))] = np.nan
    return out


def holds(t_gt, v_gt, t_frames, v_frames):
    """Each steady hold: [start time, tunnel mean, camera median, camera/tunnel]."""
    out, start = [], 0
    for i in range(1, len(t_gt) + 1):
        if i == len(t_gt) or abs(v_gt[i] - v_gt[start]) > HOLD_SPREAD:
            if t_gt[i - 1] - t_gt[start] >= HOLD_S and v_gt[start] > 1.0:
                a, b = np.searchsorted(t_frames, [t_gt[start], t_gt[i - 1]])
                cam = v_frames[a:b]
                cam = cam[np.isfinite(cam)]
                if cam.size:
                    g = float(np.mean(v_gt[start:i]))
                    c = float(np.median(cam))
                    out.append([float(t_gt[start]), round(g, 2), round(c, 2), round(c / g, 3)])
            start = i
    return out
