"""tap_test.py: a simulated tap test, seen through the real lens, gives back the pendulum it came from."""
import math

import cv2
import numpy as np
import pytest

import tap_test
import track_ball

HINGE = (640.0, 230.0)      # px, through a perfect lens
MM_PER_PX = 0.2
FN, ZETA, FRICTION_DEG = 1.52, 0.03, 0.3


def swing(taps=(0.0, 30.0, 60.0), length=90.0, tap_deg=18.0, fps=120):
    """The pendulum's angle at each frame: tapped from rest, ringing down with viscous and dry friction, and
    sticking once dry friction can hold it."""
    w, dt, fric = 2 * math.pi * FN, 1e-4, math.radians(FRICTION_DEG)
    th, om, out, next_frame = 0.0, 0.0, [], 0.0
    tap_times = list(taps)
    for i in range(int(length / dt)):
        t = i * dt
        if tap_times and t >= tap_times[0]:
            om, tap_times = w * math.radians(tap_deg), tap_times[1:]
        acc = -w * w * math.sin(th) - 2 * ZETA * w * om
        if om != 0.0:
            acc -= w * w * fric * math.copysign(1, om)
            new_om = om + acc * dt
            if new_om * om < 0 and abs(math.sin(th)) < fric:    # it stops, and friction holds it there
                new_om = 0.0
            om = new_om
        th += om * dt
        if t >= next_frame:
            out.append((t, th))
            next_frame += 1 / fps
    return np.array(out)


def through_the_lens(points):
    """Pixels as our lens shows them: the perfect-lens points, bent by DISTORTION."""
    fx, fy, cx, cy = track_ball.CAMERA
    m = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], np.float64)
    rays = np.column_stack([(points[:, 0] - cx) / fx, (points[:, 1] - cy) / fy, np.ones(len(points))])
    img, _ = cv2.projectPoints(rays, np.zeros(3), np.zeros(3), m, np.array(track_ball.DISTORTION, np.float64))
    return img.reshape(-1, 2)


def recorded_taps(tmp_path, monkeypatch):
    monkeypatch.setattr(track_ball, "RECORD_DIR", str(tmp_path))
    rng = np.random.default_rng(3)
    s = swing()
    arm_px = track_ball.ARM_MM / MM_PER_PX
    ideal = np.column_stack([HINGE[0] + arm_px * np.sin(s[:, 1]), HINGE[1] + arm_px * np.cos(s[:, 1])])
    seen = through_the_lens(ideal) + rng.normal(0, 0.15, ideal.shape)
    rest = through_the_lens(np.array([[HINGE[0], HINGE[1] + arm_px]]))[0]
    setup = {"rest_px": [round(float(rest[0]), 1), round(float(rest[1]), 1)], "ball_px": 40 / MM_PER_PX}
    f = track_ball.start_recording(setup, MM_PER_PX)
    for (t, _), (x, y) in zip(s, seen):
        f.write(track_ball.frame_row(1.8e9 + t, (x, y, 100.0), 0.0, 0.0))
    f.close()
    return f.name


def test_the_tap_test_measures_the_pendulum_it_was_given(tmp_path, monkeypatch):
    a = tap_test.analyse(recorded_taps(tmp_path, monkeypatch))
    assert a["taps"] == 3
    assert a["hinge_px"][0] == pytest.approx(HINGE[0], abs=3) and a["hinge_px"][1] == pytest.approx(HINGE[1], abs=3)
    assert a["arm_mm"] == pytest.approx(track_ball.ARM_MM, rel=0.01)
    assert a["fn"] == pytest.approx(FN, rel=0.01)
    assert a["zeta"] == pytest.approx(ZETA, abs=0.01)
    assert a["friction_deg"] == pytest.approx(FRICTION_DEG, abs=0.08)
    assert max(abs(s) for s in a["settled_deg"]) <= FRICTION_DEG + 0.1     # it stuck within the dead band


def test_without_removing_the_lens_bending_the_arm_comes_out_wrong(tmp_path, monkeypatch):
    path = recorded_taps(tmp_path, monkeypatch)
    monkeypatch.setattr(tap_test, "undistort", lambda xy: np.asarray(xy, float))
    assert abs(tap_test.analyse(path)["arm_mm"] / track_ball.ARM_MM - 1) > 0.01


def test_the_main_command_prints_the_arm_to_use(tmp_path, monkeypatch, capsys):
    recorded_taps(tmp_path, monkeypatch)
    monkeypatch.setattr("sys.argv", ["tap_test.py"])                       # the newest file in RECORD_DIR
    tap_test.main()
    out = capsys.readouterr().out
    assert "mm_per_px=0.2000" in out and "zeta" in out and "uN m" in out
