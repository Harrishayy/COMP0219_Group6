"""Calibration from one recorded run, and the pluck test.

The run is what the laptop recorded: the Wind Tunnel Logger's files in the tunnel, or the screen simulator's in a
rehearsal. Both write <run>_aligned.csv (ground truth with the nearest board line) and <run>_student.csv (every
board line). The board streamed speeds through the map it ran with, so that map's inverse recovers the reading d
(how far the ball moved, mm) at every line; nothing has to be copied off the Pi. `fit_pendulum` then fits
v = k·√tan θ(d; arm) (or the full law with the straw and the drag curve, models.py) to the ground truth in 2–10 m/s only (what the demo scores), searching the time shift between
the two (camera latency against the pitot's lag) and, unless it is pinned, the arm.

The simple tracker can do better: `track_ball.py --record` saves every frame's reading on the Pi, with the K and
ARM_MM it ran with. `load_frames` reads that file, and `arrival_delay` puts its times on the laptop's clock by
matching its speeds to the lines the logger received. The fit then uses the shift the camera measured, at the
camera's own frame times, and `write_matched` saves every frame beside the true speed.

pluck gives the ball's natural frequency and damping from a free decay (deflect it in still air, let go).
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np

from . import demo
from .models import Pendulum


def _columns(path, *names):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    out = []
    for name in names:
        out.append(np.array([float(r[name]) if r.get(name) not in ("", None) else np.nan for r in rows]))
    return out


def load_run(aligned) -> dict:
    """Ground truth (t_gt, v_gt), the board's lines (t_st, v_st) and the simulator's notes (meta) for one run."""
    aligned = Path(aligned)
    stem = str(aligned)[: -len("_aligned.csv")] if aligned.name.endswith("_aligned.csv") else str(aligned.with_suffix(""))
    t_gt, v_gt, v_pair = _columns(aligned, "timestamp_epoch", "ground_truth_mps", "student_mps")
    student = Path(stem + "_student.csv")
    if student.exists():
        with open(student, newline="") as f:
            col = "value_raw_mps" if "value_raw_mps" in (csv.DictReader(f).fieldnames or []) else "value_mps"
        t_st, v_st = _columns(student, "timestamp_epoch", col)
    else:
        ok = np.isfinite(v_pair)
        t_st, v_st = t_gt[ok], v_pair[ok]
    meta = Path(stem + "_meta.json")
    return {"t_gt": t_gt, "v_gt": v_gt, "t_st": t_st, "v_st": v_st,
            "meta": json.loads(meta.read_text()) if meta.exists() else {}}


def join(runs) -> dict:
    """Several runs as one, in time order: a fit over all of them (the protocol in both orders, say)."""
    runs = sorted(runs, key=lambda r: r["t_gt"][0])
    out = {key: np.concatenate([r[key] for r in runs]) for key in ("t_gt", "v_gt", "t_st", "v_st")}
    return dict(out, meta=runs[0]["meta"])


def load_frames(path) -> dict:
    """A frames file from `track_ball.py --record`: each frame's time on the Pi's clock (t), the ball's position
    (x, y, px), its shift from rest (d, mm; NaN where the ball was lost) and the speed sent (v), with the settings
    from its `# track_ball K=… ARM_MM=… BETA=… CD_RE=…` lines (meta)."""
    meta, rows = {}, []
    with open(path) as f:
        for line in f:
            if line.startswith("#"):
                for word in line.split():
                    key, sep, value = word.partition("=")
                    if sep:
                        meta[key] = float(value)
            elif line[:1].isdigit():
                rows.append([float(c) if c else np.nan for c in line.strip().split(",")])
    if not rows or "K" not in meta or "ARM_MM" not in meta:
        raise ValueError(f"{path} is not a frames file from track_ball.py --record")
    a = np.array(rows)
    return {"t": a[:, 0], "x": a[:, 1], "y": a[:, 2], "d": a[:, 4], "v": a[:, 5], "meta": meta}


def _mismatch(t_st, v_st, t_fr, v_fr, delay):
    """Mean difference between the lines the laptop received and the frame speeds, were each line to arrive
    `delay` after its frame. A line carries the newest frame's speed (the tracker holds it between frames)."""
    i = np.searchsorted(t_fr, t_st - delay, side="right") - 1
    ok = (i >= 0) & (t_st - delay <= t_fr[-1])
    return float(np.mean(np.abs(v_st[ok] - v_fr[i[ok]]))) if ok.sum() > 100 else np.inf


def arrival_delay(t_st, v_st, t_fr, v_fr, span: float = 2.0) -> dict:
    """How long after a frame was taken its speed reached the laptop: the delay that makes the frames file's
    speeds equal the logger's lines. It is the latency plus any difference between the Pi's clock and the laptop's,
    so adding it to the frame times puts them on the laptop's clock, however far apart the two clocks are.

    Clocks within `span` seconds (both set from the network): search there. If nothing matches, the Pi's clock is
    wrong (it has no battery, so offline it wakes up at an old time): then the speeds' shape gives the difference."""
    t_st, v_st = np.asarray(t_st, float), np.asarray(v_st, float)
    if t_st.size > 20000:                                   # plenty to match on, and quick
        pick = np.linspace(0, t_st.size - 1, 20000).astype(int)
        t_st, v_st = t_st[pick], v_st[pick]

    def search(centre, half, step):
        delays = centre + np.arange(-half, half + step / 2, step)
        miss = np.array([_mismatch(t_st, v_st, t_fr, v_fr, x) for x in delays])
        return float(delays[np.argmin(miss)]), float(miss.min()), float(np.median(miss))

    best, miss, typical = search(0.0, span, 0.01)
    by_shape = abs(best) > span - 0.02 or not miss < 0.5 * typical      # no delay in reach stands out
    if by_shape:
        rate = 20.0                                         # cross-correlate the two speed traces, 20 a second
        a = np.interp(np.arange(t_st[0], t_st[-1], 1 / rate), t_st, v_st)
        b = np.interp(np.arange(t_fr[0], t_fr[-1], 1 / rate), t_fr, v_fr)
        n = a.size + b.size
        c = np.fft.irfft(np.fft.rfft(a - a.mean(), n) * np.conj(np.fft.rfft(b - b.mean(), n)), n)
        lag = int(np.argmax(c))
        best = (t_st[0] - t_fr[0]) + (lag - n if lag > n // 2 else lag) / rate
        best, miss, typical = search(best, 0.2, 0.01)
        if not miss < 0.5 * typical:
            raise ValueError("the frames file and the logger's lines do not match: are they from the same run?")
    best, miss, _ = search(best, 0.012, 0.001)
    return {"delay": best, "mismatch": miss, "by_shape": by_shape}


def write_matched(path, t_gt, v_gt, t, frames, shift: float, model) -> int:
    """Every frame beside the true speed, as a CSV: the camera's rate, the tunnel's truth. `t` is the frames' time
    on the laptop's clock. truth_mps is the tunnel's reading at that moment (how the logger scores);
    truth_matched_mps is its reading once it has caught up, the fitted `shift` away (how the fit pairs them)."""
    i = np.clip(np.searchsorted(t_gt, t), 1, len(t_gt) - 1)
    near = np.minimum(np.abs(t_gt[i - 1] - t), np.abs(t_gt[i] - t)) < 1.0     # inside a run, not between two
    fitted = model.speed(np.nan_to_num(frames["d"]))
    cols = [t, frames["x"], frames["y"], frames["d"], frames["v"], np.interp(t, t_gt, v_gt),
            np.interp(t - shift, t_gt, v_gt), np.where(np.isfinite(frames["d"]), fitted, np.nan)]
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_epoch", "x_px", "y_px", "shift_mm", "sent_mps", "truth_mps", "truth_matched_mps",
                    "fitted_mps"])
        for row in np.column_stack(cols)[near]:
            w.writerow([f"{row[0]:.6f}"] + ["" if np.isnan(c) else f"{c:.3f}" for c in row[1:]])
    return int(near.sum())


def readings(model, v, v_max: float = 15.0):
    """The reading d behind each streamed speed (NaN where the output sat at 0 or at the clamp)."""
    v = np.asarray(v, float)
    d = model.reading(v)
    return np.where((v > 0.05) & (v < v_max - 0.01), d, np.nan)


def fit_pendulum(t_gt, v_gt, t_st, d_st, arm: float, fit_arm: bool = True, band=demo.SCORED,
                 shifts=np.arange(-0.6, 0.601, 0.02), law: Pendulum | None = None) -> dict:
    """Best (k, arm, shift) for v_gt(t) ≈ k·√tan θ(d_st(t + shift); arm), least squares on v_gt in the band.

    `law` gives the full law's β and drag curve (models.Pendulum), which stay as they are: then it fits
    v_gt ≈ k·√(tan θ / (Cd(v_gt)/cd_ref + β·cos θ)), taking each Cd at the true speed, so k is still linear."""
    law = law or Pendulum()
    shape = {"beta": law.beta, "cd_re": law.cd_re, "cd_ref": law.cd_ref, "ball_mm": law.ball_mm}
    t_gt, v_gt = np.asarray(t_gt, float), np.asarray(v_gt, float)
    t_st, d_st = np.asarray(t_st, float), np.asarray(d_st, float)
    ok = np.isfinite(d_st)
    arms = arm * np.linspace(0.6, 1.6, 51) if fit_arm else np.array([arm])
    in_band = (v_gt >= band[0]) & (v_gt <= band[1])
    best = None
    for s in shifts:
        d = np.interp(t_gt + s, t_st[ok], d_st[ok], left=np.nan, right=np.nan)
        keep = in_band & np.isfinite(d)
        if keep.sum() < 50:
            continue
        dd, g = d[keep], v_gt[keep]
        for a in arms:
            th = Pendulum(1.0, a).theta(dd)
            w = np.sqrt(np.tan(th) / (law.drag_ratio(g) + law.beta * np.cos(th)))
            k = float(np.sum(w * g) / max(float(np.sum(w * w)), 1e-12))   # sums, not @: macOS Accelerate
            e = k * w - g                                                  # warns spuriously in matmul
            mse = float(np.mean(e * e))
            if best is None or mse < best["mse"]:
                best = {"model": Pendulum(k=k, arm_mm=float(a), **shape), "shift": float(s), "mse": mse,
                        "bias": float(e.mean()), "sigma": float(e.std()), "n": int(e.size)}
    if best is None:
        raise ValueError("no ground truth in 2–10 m/s overlapping the board's lines")
    return best


def pluck(t, y) -> dict:
    """Natural frequency and damping ratio from a free decay, by peak spacing and logarithmic decrement."""
    t, y = np.asarray(t, float), np.asarray(y, float)
    tail = y[int(0.8 * y.size):]
    x = y - tail.mean()
    i = np.flatnonzero((x[1:-1] > x[:-2]) & (x[1:-1] >= x[2:]) & (x[1:-1] > 0)) + 1
    i = i[x[i] > 0.05 * x[i].max()] if i.size else i
    if i.size < 3:
        raise ValueError("need at least three peaks: deflect it further, or record longer")
    td = float(np.mean(np.diff(t[i])))
    delta = float(np.mean(np.log(x[i][:-1] / x[i][1:])))
    zeta = delta / math.sqrt(4 * math.pi ** 2 + delta ** 2)
    fd = 1.0 / td
    return {"fn": fd / math.sqrt(1 - zeta ** 2), "zeta": zeta, "fd": fd, "peaks": int(i.size)}
