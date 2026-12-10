import sys, json, numpy as np
sys.path.insert(0, "/home/comp0219/COMP0219_Group6/cw2/pi")
import runfiles as rf, track_ball as tb
from aircam.models import Pendulum
R = "/home/comp0219/track_ball_runs/"
cal = json.load(open("/home/comp0219/COMP0219_Group6/cw2/pi/calibration.json"))
law = Pendulum(k=1.0, arm_mm=cal["ARM_MM"], beta=cal["BETA"], cd_re=cal["CD_FROM_RE"], cd_ref=tb.CD_REF,
               ball_mm=tb.BALL_MM)
TRUE_REST = (673.4, 592.8)          # run 1's zero, taken with the ball hanging free
runs = [("run 1", "frames_20261210_111428.csv", "run_20261210_111425_aligned.csv"),
        ("run 2", "frames_20261210_111637.csv", "run_20261210_111634_aligned.csv")]
for name, fr, vd in runs:
    F = rf.Frames([R + fr]); F.read(); f = F.arrays()
    G = rf.Tunnel(R + vd); G.read(); g = G.arrays()
    for label, rest in (("own zero", None), ("run 1's zero", TRUE_REST)):
        if rest:
            f = dict(f, rest_x=np.full_like(f["x"], rest[0]), rest_y=np.full_like(f["y"], rest[1]))
        d = rf.shifts(f)
        unit = rf.held(np.where(np.isfinite(d), law.speed(np.nan_to_num(d)), np.nan))   # speed at K = 1
        t0, t1 = max(f["t"][0], g["t"][0]), min(f["t"][-1], g["t"][-1])
        m = (g["t"] >= t0) & (g["t"] <= t1)
        tg, vg = g["t"][m], g["v"][m]
        s = rf.score(tg, vg, f["t"], cal["K"] * unit)
        idx = rf.pair(tg, f["t"])
        ok = (idx >= 0) & (vg >= 2) & (vg <= 10)
        u = unit[idx[ok]]; k = float(np.sum(vg[ok] * u) / np.sum(u * u))
        sk = rf.score(tg, vg, f["t"], k * unit)
        print(f"{name} {label:13s}: K {cal['K']} MSE {s['mse']:.3f} bias {s['bias']:+.3f} | best K {k:.2f} "
              f"MSE {sk['mse']:.3f} bias {sk['bias']:+.3f}")
