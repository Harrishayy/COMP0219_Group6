"""The calibration law (aircam/models.py), the fit to a logger run (aircam/fit.py) and the demo's scoring (demo.py)."""
import math
from pathlib import Path

import numpy as np
import pytest

from aircam import demo, fit, models


def test_pendulum_law_round_trip_and_physics():
    m = models.Pendulum(k=8.6, arm_mm=150.0)
    v = np.array([2.0, 5.0, 10.0])
    assert np.allclose(m.speed(m.reading(v)), v)
    assert m.speed(0.0) == 0.0 and m.speed(-3.0) == 0.0               # below rest reads zero, not NaN
    assert np.all(np.diff(m.speed(np.linspace(0, 400, 200))) >= 0)    # monotone, clamped past 80°
    # a bare ping pong ball: tanθ = drag/weight, so k = √(2mg/(ρ Cd A)) ≈ 8.6 m/s
    assert math.sqrt(2 * 0.0027 * 9.81 / (1.2 * 0.47 * math.pi * 0.02 ** 2)) == pytest.approx(8.6, abs=0.1)
    assert math.degrees(float(m.theta(m.reading(10.0)))) == pytest.approx(53.4, abs=0.5)


def _write_run(tmp_path, t_gt, v_gt, t_st, v_st, student_col="value_raw_mps"):
    stem = tmp_path / "run_x"
    paired = demo.align(t_gt, t_st, v_st)
    with open(f"{stem}_aligned.csv", "w") as f:
        f.write("timestamp_iso,timestamp_epoch,ground_truth_mps,student_mps\n")
        for t, g, s in zip(t_gt, v_gt, paired):
            f.write(f"x,{t:.6f},{g:.6f},{'' if np.isnan(s) else f'{s:.6f}'}\n")
    with open(f"{stem}_student.csv", "w") as f:
        f.write(f"timestamp_epoch,{student_col}\n")
        for t, s in zip(t_st, v_st):
            f.write(f"{t:.6f},{s:.6f}\n")
    return Path(f"{stem}_aligned.csv")


def test_fit_recovers_k_arm_and_shift_from_a_logger_run(tmp_path):
    true, ran = models.Pendulum(k=9.3, arm_mm=135.0), models.Pendulum(k=8.6, arm_mm=150.0)
    t, v = demo.profile(dt=0.005)
    t = t + 1.79e9
    d = true.reading(v)                                # what the ball did
    t_st, v_st = t + 0.08, ran.speed(d)                # streamed through the old map, 80 ms late
    tg, vg = demo.ground_truth(t, v, rate_hz=200.0, sigma=0.03)
    path = _write_run(tmp_path, tg, vg, t_st, v_st)
    run = fit.load_run(path)
    assert run["t_st"].size == t_st.size
    r = fit.fit_pendulum(run["t_gt"], run["v_gt"], run["t_st"], fit.readings(ran, run["v_st"]), arm=150.0)
    assert r["model"].k == pytest.approx(9.3, rel=0.02) and r["model"].arm_mm == pytest.approx(135, rel=0.05)
    assert r["shift"] == pytest.approx(0.08, abs=0.021)


def test_demo_profile_matches_the_email_graph():
    t, v = demo.profile(full=10.0, order="2", still=0.0)
    at_ = lambda s: v[np.searchsorted(t, s) - 1]
    assert at_(3.0) == pytest.approx(8.9, abs=0.2)     # first pulse peak ≈ 0.89 full
    assert at_(6.0) == pytest.approx(4.8, abs=0.3)     # dip ≈ 0.48 full
    assert at_(9.0) == pytest.approx(9.4, abs=0.2)     # second peak ≈ 0.94 full


def test_score_pairs_within_150_ms_and_band():
    tg = np.array([0.0, 1.0, 2.0, 3.0])
    vg = np.array([1.0, 5.0, 6.0, 11.0])               # first and last are outside 2–10
    s = demo.score(tg, vg, ts=np.array([0.0, 1.1, 2.3, 3.0]), vs=np.array([0, 5.5, 9, 11]))
    assert s["n"] == 1 and s["mse"] == pytest.approx(0.25)   # 2.0 has no board sample within 150 ms
