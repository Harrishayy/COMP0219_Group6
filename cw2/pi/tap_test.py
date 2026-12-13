"""The still-air tap test: what the pendulum is, measured from how it swings. No tunnel needed.

On the Pi, fan off:

    python3 track_ball.py --record --show   # wait for "Tracking", tap the ball out to ~15-20 degrees, let it ring
                                            # down until it is still (~20-30 s), tap again: 3-5 taps, then Q
    python3 tap_test.py                     # reads the newest frames file in ~/track_ball_runs (or give its path)

From the ball's path and swing it measures:
  1. The hinge and the arm. The ball swings on a circle round the hinge, so a least-squares circle through its
     centres gives both: ARM_MM is measured, not taken from CAD. The lens's bending is removed first (CAMERA and
     DISTORTION in track_ball.py, from the week 7 calibration), or the circle would come out squashed.
  2. The natural frequency fn. From it: the moment of inertia, I = MOMENT_GMM * g / (2 pi fn)^2, and the
     equivalent length g / (2 pi fn)^2, which should be close to ARM_MM (the ball carries ~95 % of the inertia).
  3. The damping. Each half swing, the swing (peak to peak) is a fraction r of the one before (viscous losses:
     the air, the bearings' grease) minus a fixed step (dry friction in the bearings):
         swing[n+1] = r * swing[n] - 4 * friction angle
     so a straight line through the pairs (swing[n], swing[n+1]) gives both. r gives the damping ratio zeta; the
     friction angle is the dead band, how far from true rest the ball can stick, and x MOMENT * g is the friction
     torque.
  4. Where the ball settled after each tap. A spread means it sticks: the dead band, seen directly.
"""
import glob
import math
import os
import sys

import cv2
import numpy as np

import track_ball as tb

G = 9.81
NEW_TAP = 1.3       # a swing this much bigger than the one before is a new tap, not part of the ring-down
MIN_SWING_DEG = 0.5  # smaller turns are camera noise, not swings


def load(path):
    """The frames file's times and ball centres (frames with the ball found), and its # settings."""
    t, xy, meta = [], [], {}
    with open(path) as f:
        for line in f:
            if line.startswith("#"):
                for word in line.split():
                    key, sep, value = word.partition("=")
                    if sep:
                        meta[key] = float(value)
            elif line[:1].isdigit():
                cols = line.strip().split(",")
                if cols[1]:
                    t.append(float(cols[0]))
                    xy.append((float(cols[1]), float(cols[2])))
    if not t or "rest_x" not in meta:
        raise SystemExit(f"{path}: no tracked frames. Record with: python3 track_ball.py --record")
    return np.array(t), np.array(xy), meta


def undistort(xy):
    """Where each point would be through a perfect (pinhole) lens, still in pixels."""
    fx, fy, cx, cy = tb.CAMERA
    m = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], np.float64)
    pts = np.asarray(xy, np.float64).reshape(-1, 1, 2)
    return cv2.undistortPoints(pts, m, np.array(tb.DISTORTION, np.float64), P=m).reshape(-1, 2)


def fit_circle(xy):
    """Centre (x, y) and radius of the least-squares circle through the points: an algebraic fit, then a few
    Gauss-Newton steps on the true distances (the algebraic fit alone is biased on a short arc)."""
    x, y = xy[:, 0], xy[:, 1]
    a = np.column_stack([x, y, np.ones_like(x)])
    c = np.linalg.lstsq(a, x * x + y * y, rcond=None)[0]
    cx, cy = c[0] / 2, c[1] / 2
    r = math.sqrt(c[2] + cx * cx + cy * cy)
    for _ in range(20):
        dx, dy = x - cx, y - cy
        d = np.hypot(dx, dy)
        jac = np.column_stack([-dx / d, -dy / d, -np.ones_like(d)])
        step = np.linalg.lstsq(jac, -(d - r), rcond=None)[0]
        cx, cy, r = cx + step[0], cy + step[1], r + step[2]
        if np.abs(step).max() < 1e-6:
            break
    return cx, cy, r


def turning_points(theta):
    """Indices of the swing's turning points: alternate highs and lows, each at least MIN_SWING_DEG from the last."""
    smooth = np.convolve(theta, np.ones(5) / 5, mode="same")
    keep, rising = [0], None
    for i in range(1, len(smooth)):
        step = smooth[i] - smooth[keep[-1]]
        if rising is None:
            if abs(step) > math.radians(MIN_SWING_DEG):
                rising = step > 0
                keep.append(i)
        elif (step > 0) == rising:                          # still going the same way: move the turning point on
            keep[-1] = i
        elif abs(step) > math.radians(MIN_SWING_DEG):       # turned round
            rising = not rising
            keep.append(i)
    return np.array(keep[1:-1], int)                        # the first and last are where the file starts and ends


def turn_times(t, theta, tp):
    """Each turning point's time, between frames: the top of a parabola through it and its two neighbours."""
    i = np.clip(tp, 1, len(t) - 2)
    a, b, c = theta[i - 1], theta[i], theta[i + 1]
    bend = a - 2 * b + c
    off = np.where(np.abs(bend) > 1e-12, 0.5 * (a - c) / np.where(bend == 0, 1, bend), 0.0)
    return t[i] + np.clip(off, -0.5, 0.5) * (t[i + 1] - t[i - 1]) / 2


def split_taps(when, swing):
    """The turning points, one list per tap. A tap starts after the ball has been still (a gap of more than two
    half swings) or when a swing is much bigger than the one before."""
    half = float(np.median(np.diff(when)))
    taps, cur = [], [0]
    for i in range(1, len(when)):
        gap = when[i] - when[i - 1] > 2 * half
        bigger = i >= 2 and swing[i - 1] > NEW_TAP * swing[i - 2] and not (when[i - 1] - when[i - 2] > 2 * half)
        if gap or bigger:
            taps.append(cur)
            cur = [i - 1] if bigger and not gap else [i]
        else:
            cur.append(i)
    taps.append(cur)
    return [np.array(x) for x in taps if len(x) >= 3]


def swing_centre(angles):
    """The angle the ball swings about (its true rest), from the turning points. A ring-down's turning points are a
    geometric sequence about the centre, angle[k] = centre + c * r**k, so any three in a row give the centre,
    centre = (a0*a2 - a1**2) / (a0 + a2 - 2*a1), whatever the decay r. Dry friction changes where the ball stops,
    not the centre it swings about, so this finds true rest even when the ball sticks mm away from it."""
    a = np.asarray(angles, float)
    est = []
    for i in range(len(a) - 2):
        den = a[i] + a[i + 2] - 2 * a[i + 1]
        if abs(den) > 1e-9:
            est.append((a[i] * a[i + 2] - a[i + 1] ** 2) / den)
    return float(np.median(est)) if est else float("nan")     # median: the last tiny swings are the noisiest


def analyse(path):
    t, xy, meta = load(path)
    pts = undistort(xy)
    hx, hy, arm_px = fit_circle(pts)
    rest = undistort([[meta["rest_x"], meta["rest_y"]]])[0]
    mm_per_px = meta.get("mm_per_px", tb.BALL_MM / meta.get("ball_px", 1.0))
    # The angle from rest, seen from the hinge
    theta = np.arctan2(pts[:, 0] - hx, pts[:, 1] - hy) - math.atan2(rest[0] - hx, rest[1] - hy)
    theta = (theta + math.pi) % (2 * math.pi) - math.pi

    tp = turning_points(theta)
    if len(tp) < 6:
        raise SystemExit("Fewer than six swings found: tap the ball harder (15-20 degrees) and record longer.")
    when = turn_times(t, theta, tp)
    taps = split_taps(when, np.abs(np.diff(theta[tp])))
    pairs, halves, amps, settled, centres = [], [], [], [], []
    for n, tap in enumerate(taps):
        swing = np.abs(np.diff(theta[tp[tap]]))             # peak to peak, each half swing
        pairs += list(zip(swing[:-1], swing[1:]))
        halves += list(np.diff(when[tap]))
        amps += list(swing / 2)
        c = swing_centre(theta[tp[tap]])                    # the angle this tap swung about: true rest
        if np.isfinite(c):
            centres.append(c)
        # Where it settled: the second before the next tap (or the file's end), if it had stopped swinging by then
        stop = when[taps[n + 1][0]] - 0.3 if n + 1 < len(taps) else t[-1]
        quiet = (t > stop - 1.0) & (t <= stop) & (t > when[tap[-1]] + 0.3)
        if quiet.sum() > 30:
            settled.append(float(np.median(theta[quiet])))
    if len(pairs) < 3:
        raise SystemExit("Too few swings in a row: let each tap ring down for longer before the next.")
    # Damping: swing[n+1] = r * swing[n] - 4 * friction
    p = np.array(pairs)
    r, c = np.linalg.lstsq(np.column_stack([p[:, 0], np.ones(len(p))]), p[:, 1], rcond=None)[0]
    friction = max(-c / 4, 0.0)
    delta = -2 * math.log(min(max(r, 1e-6), 1 - 1e-9))     # per full cycle
    zeta = delta / math.sqrt(4 * math.pi ** 2 + delta ** 2)
    # Frequency: two half swings a cycle. A big swing is slightly slower: T = T0 (1 + amplitude^2 / 16)
    fd = 1 / (2 * float(np.mean(halves)))
    fn = fd * (1 + float(np.mean(np.square(amps))) / 16) / math.sqrt(1 - zeta ** 2)
    moment = tb.MOMENT_GMM * 1e-6 * G                       # N*m per radian, near rest
    w2 = (2 * math.pi * fn) ** 2
    return {"file": path, "frames": len(t), "hinge_px": (hx, hy), "arm_px": arm_px, "arm_mm": arm_px * mm_per_px,
            "swings": len(halves), "taps": len(taps), "max_swing_deg": math.degrees(max(amps)),
            "fn": fn, "fd": fd, "zeta": zeta, "r": r, "friction_deg": math.degrees(friction),
            "friction_unm": friction * moment * 1e6, "inertia": moment / w2, "length_mm": 1000 * G / w2,
            "mm_per_px": mm_per_px, "settled_deg": [math.degrees(s) for s in settled],
            "swing_centre_deg": [math.degrees(c) for c in centres]}


def deadband_at(speed, friction_deg):
    """The speed error a stuck ball gives at this airspeed: the reading `friction_deg` above its true angle."""
    lo, hi = 0.0, 2 * tb.ARM_MM * math.sin(math.radians(40))
    for _ in range(60):                                     # the shift for this speed, by bisection
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if tb.speed_from_shift(mid) < speed else (lo, mid)
    angle = 2 * math.asin(lo / (2 * tb.ARM_MM)) + math.radians(friction_deg)
    return tb.speed_from_shift(2 * tb.ARM_MM * math.sin(angle / 2)) / speed - 1


def main():
    if len(sys.argv) > 1:
        path = sys.argv[1]
    else:
        files = sorted(glob.glob(os.path.join(tb.RECORD_DIR, "frames_*.csv")))
        if not files:
            raise SystemExit(f"No frames file in {tb.RECORD_DIR}: record one with python3 track_ball.py --record")
        path = files[-1]
    a = analyse(path)
    print(f"{a['file']}: {a['frames']} frames, {a['taps']} tap(s), {a['swings']} half swings, "
          f"the biggest {a['max_swing_deg']:.1f} degrees")
    print(f"Hinge      ({a['hinge_px'][0]:.1f}, {a['hinge_px'][1]:.1f}) px (lens bending removed)")
    print(f"Arm        {a['arm_px']:.1f} px = {a['arm_mm']:.1f} mm   (ARM_MM is {tb.ARM_MM:g})")
    print(f"Frequency  fn {a['fn']:.3f} Hz (damped {a['fd']:.3f} Hz)")
    print(f"           equivalent length {a['length_mm']:.1f} mm   (close to the arm if the ball carries the weight)")
    print(f"           inertia {a['inertia']:.3e} kg m^2   (from MOMENT_GMM {tb.MOMENT_GMM:g}; CAD 3.70e-05)")
    print(f"Damping    zeta {a['zeta']:.3f}   (each half swing keeps {a['r']:.3f} of the last)")
    print(f"Friction   {a['friction_deg']:.2f} degrees dead band = {a['friction_unm']:.0f} uN m   "
          f"(CAD assumed 20 uN m); at 2 m/s that is {100 * deadband_at(2.0, a['friction_deg']):+.1f} %, "
          f"at 4 m/s {100 * deadband_at(4.0, a['friction_deg']):+.1f} %")
    if len(a["settled_deg"]) > 1:
        s = a["settled_deg"]
        print(f"Settled at {', '.join(f'{x:+.2f}' for x in s)} degrees from rest: spread {max(s) - min(s):.2f} "
              f"(a spread like the dead band means it sticks)")
    if len(a["swing_centre_deg"]) > 1:
        c = a["swing_centre_deg"]
        per_deg = math.pi / 180 * tb.ARM_MM                 # one degree at the ball, in mm along the arc
        print(f"Swing centre {', '.join(f'{x:+.2f}' for x in c)} degrees from rest (where each tap swung about, "
              f"i.e. true rest, not where it stuck): spread {max(c) - min(c):.2f} deg = {(max(c) - min(c)) * per_deg:.1f}"
              f" mm, mean {abs(np.mean(c)) * per_deg:.1f} mm from the recorded zero")
        if a["settled_deg"]:
            sp_set = (max(a["settled_deg"]) - min(a["settled_deg"])) * per_deg
            print(f"  Settled spread {sp_set:.1f} mm vs swing-centre spread {(max(c) - min(c)) * per_deg:.1f} mm: if "
                  "the first is much larger, the ball sticks off-rest and taring to this swing centre would be truer\n"
                  "  than waiting for it to settle; if both are small, the ordinary still-air zero is fine.")
    print("Pixels to mm: the arm in px is exact, so one length fixes the other. Measure the arm (hinge pin to ball\n"
          "centre) with a ruler, then:")
    print(f"  python3 track_ball.py --set arm_mm=<ruler mm> mm_per_px=<ruler mm / {a['arm_px']:.1f}>"
          f"     (with ARM_MM {tb.ARM_MM:g}: mm_per_px={tb.ARM_MM / a['arm_px']:.4f})")


if __name__ == "__main__":
    main()
