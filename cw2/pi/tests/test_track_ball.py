"""track_ball.py: the ball is found where it was drawn, and the speed matches the calibration map aircam fits."""
import cv2
import numpy as np
import pytest

import track_ball
from aircam.models import Pendulum

ORANGE = (0, 140, 255)      # B, G, R: hue 16 in OpenCV's HSV
WHITE = (235, 235, 235)


@pytest.fixture
def orange(monkeypatch):
    monkeypatch.setattr(track_ball, "LOWER", (5, 100, 100))
    monkeypatch.setattr(track_ball, "UPPER", (25, 255, 255))


def frame_with_ball(x, y, r, colour=ORANGE, seed=0):
    """A dark, noisy 1332x990 frame with a ball drawn at (x, y), anti-aliased to a sixteenth of a pixel."""
    rng = np.random.default_rng(seed)
    img = np.clip(rng.normal(40, 6, (990, 1332, 3)), 0, 255).astype(np.uint8)
    cv2.circle(img, (round(x * 16), round(y * 16)), round(r * 16), colour, -1, cv2.LINE_AA, shift=4)
    return img


@pytest.mark.parametrize("x,y,r", [(412.3, 287.6, 30.0), (900.8, 640.2, 18.0), (60.5, 930.25, 24.0)])
def test_finds_an_orange_ball_where_it_is(orange, x, y, r):
    bx, by, br = track_ball.find_ball(frame_with_ball(x, y, r))
    assert abs(bx - x) < 0.3 and abs(by - y) < 0.3
    assert abs(br - r) < 1.5


def test_no_ball_is_none(orange):
    assert track_ball.find_ball(frame_with_ball(-100, -100, 20)) is None


def test_takes_the_ball_not_a_smaller_speck(orange):
    img = frame_with_ball(500, 400, 25)
    cv2.circle(img, (200, 200), 6, ORANGE, -1)
    bx, by, _ = track_ball.find_ball(img)
    assert abs(bx - 500) < 0.5 and abs(by - 400) < 0.5


@pytest.mark.parametrize("x,y,r", [(700.4, 300.7, 22.0), (412.3, 287.6, 30.0)])
def test_finds_a_white_ball_with_the_default_range(x, y, r):
    bx, by, br = track_ball.find_ball(frame_with_ball(x, y, r, colour=WHITE))
    assert abs(bx - x) < 0.3 and abs(by - y) < 0.3
    assert abs(br - r) < 1.5


def test_white_range_ignores_an_orange_ball():
    assert track_ball.find_ball(frame_with_ball(500, 400, 25, colour=ORANGE)) is None


def test_edge_width_grows_as_the_focus_goes():
    widths = []
    for sigma in [0, 1.5, 3, 5]:                            # 0 = in focus; then more and more blurred
        img = frame_with_ball(600.3, 400.6, 40, colour=WHITE)
        if sigma:
            img = cv2.GaussianBlur(img, (0, 0), sigma)
        widths.append(track_ball.edge_width(img, (600.3, 400.6, 40)))
    assert widths[0] < 3                                    # a sharp edge is ~2 px wide
    assert widths == sorted(widths) and widths[-1] > 2.5 * widths[0]


def test_edge_width_does_not_depend_on_brightness():
    bright = track_ball.edge_width(frame_with_ball(600, 400, 40, colour=WHITE), (600, 400, 40))
    dim = track_ball.edge_width(frame_with_ball(600, 400, 40, colour=(120, 120, 120)), (600, 400, 40))
    assert dim == pytest.approx(bright, rel=0.15)


def test_distance_from_size():
    # A 40 mm ball 30 px wide (radius 15) with a 1935 px focal length is 1935 * 40 / 30 = 2580 mm away.
    assert track_ball.distance_mm(15.0) == pytest.approx(track_ball.FOCAL_PX * 40 / 30)


def test_setup_check_names_what_changed(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(track_ball, "REFERENCE_FILE", str(tmp_path / "ref.json"))
    setup = {"rest_px": [600.0, 400.0], "ball_px": 60.0, "distance_mm": 1290, "edge_px": 2.0,
             "exposure_us": 8000, "gain": 16.0, "focal_px": 1935.0}
    assert track_ball.check_setup(setup) is None             # nothing saved yet
    track_ball.save_reference(setup)
    capsys.readouterr()
    assert track_ball.check_setup(setup)["ball_px"] == 60.0
    assert "matches" in capsys.readouterr().out
    track_ball.check_setup(dict(setup, rest_px=[612.0, 400.0], ball_px=63.0, edge_px=3.0, gain=8.0))
    out = capsys.readouterr().out
    assert "CHANGED" in out and "has moved" in out and "bigger" in out and "focus" in out and "gain 8.0" in out


def test_speed_matches_the_map_that_aircam_fit_fits():
    pendulum = Pendulum(k=track_ball.K, arm_mm=track_ball.ARM_MM)
    for shift_mm in [0.0, 1.0, 10.0, 60.0, 130.0, 250.0, 400.0]:
        assert track_ball.speed_from_shift(shift_mm) == pytest.approx(float(pendulum.speed(shift_mm)), abs=1e-9)


def test_speed_covers_the_demo_range():
    pendulum = Pendulum(k=track_ball.K, arm_mm=track_ball.ARM_MM)
    for v in [2.0, 5.0, 10.0]:
        assert track_ball.speed_from_shift(float(pendulum.reading(v))) == pytest.approx(v, rel=1e-6)


# ---------------------------------------------------------------- --record, and the fit from its frames file

def recorded_tunnel_run(tmp_path, monkeypatch, pi_clock=0.0, truth_hz=4.0):
    """The demo in a tunnel, as the files it leaves: the logger's two CSVs on the laptop, and the frames file
    track_ball.py --record writes on the Pi. The rig is really k 7.2, arm 138; the tracker ran with its defaults.
    The truth lags 0.4 s, lines take 15 ms to arrive, and the Pi's clock is pi_clock seconds off the laptop's."""
    import csv
    from aircam import demo
    monkeypatch.setattr(track_ball, "RECORD_DIR", str(tmp_path / "pi"))
    rng = np.random.default_rng(1)
    t, v = demo.profile(full=9.0)
    t0 = 1.8e9
    tf = np.arange(0, t[-1], 1 / 120)                                        # the camera's frames
    d = np.abs(Pendulum(k=7.2, arm_mm=138.0).reading(np.interp(tf, t, v)) + rng.normal(0, 0.05, tf.size))
    vf = np.array([track_ball.speed_from_shift(x) for x in d])
    lost = (tf > 40) & (tf < 40.5)                                           # the ball out of sight for half a second
    setup = {"rest_px": [600.0, 700.0], "ball_px": 300.0}
    frames = track_ball.start_recording(setup, 40 / 300)
    for i in range(tf.size):
        ball = None if lost[i] else (600 + d[i] * 7.5, 700.0, 150.0)
        frames.write(track_ball.frame_row(t0 + pi_clock + tf[i], ball, d[i], vf[i]))
    frames.close()
    ts = np.arange(0, t[-1], 1 / 200)                                        # the 200 lines a second, each held
    vs = np.round(vf[np.clip(np.searchsorted(tf, ts, side="right") - 1, 0, None)], 3)
    tg, vg = demo.ground_truth(t, v, rate_hz=truth_hz, tau=0.4, sigma=0.05)
    base = tmp_path / "run_test"
    with open(f"{base}_aligned.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp_epoch", "ground_truth_mps", "student_mps"])
        w.writerows(zip(t0 + tg, vg, demo.align(tg, ts + 0.015, vs)))
    with open(f"{base}_student.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp_epoch", "value_raw_mps"])
        w.writerows(zip(t0 + ts + 0.015, vs))
    return f"{base}_aligned.csv", frames.name


@pytest.mark.parametrize("pi_clock", [0.0, 0.3, -3725.0])       # in step; a little off; an offline Pi's old time
def test_fit_from_the_frames_file_finds_the_rig_whatever_the_pi_clock_says(tmp_path, monkeypatch, capsys, pi_clock):
    from aircam import __main__ as cli, fit
    aligned, frames = recorded_tunnel_run(tmp_path, monkeypatch, pi_clock)
    fr = fit.load_frames(frames)
    assert fr["meta"]["K"] == track_ball.K and fr["meta"]["ARM_MM"] == track_ball.ARM_MM
    assert np.isnan(fr["d"]).sum() in (59, 60)                               # the half second without the ball
    run = fit.load_run(aligned)
    sync = fit.arrival_delay(run["t_st"], run["v_st"], fr["t"], fr["v"])
    assert abs(sync["delay"] - (0.015 - pi_clock)) < 0.006                   # within a line or so
    assert sync["by_shape"] == (abs(pi_clock) > 2)

    cli.main(["fit", aligned, "--frames", frames])                           # no --k, no --arm
    out = capsys.readouterr().out
    k = float(out.split("K = ")[1].split()[0])
    arm = float(out.split("ARM_MM = ")[1].split()[0])
    assert abs(k - 7.2) < 0.15 and abs(arm - 138) < 6
    before, after = (float(part.split("logger MSE ")[1].split()[0]) for part in out.split("fitted"))
    assert after < 0.25 * before

    import csv
    with open(frames.replace(".csv", "_matched.csv")) as f:
        rows = list(csv.DictReader(f))
    assert len(rows) > 0.95 * len(fr["t"])                                   # every frame of the run, at 120 a second
    full = [r for r in rows if 12 < float(r["time_epoch"]) - 1.8e9 < 19]     # the first hold at full speed, 9 m/s
    err = np.array([float(r["fitted_mps"]) - float(r["truth_matched_mps"]) for r in full])
    assert len(full) > 800 and abs(err.mean()) < 0.15


def test_frames_from_another_run_are_refused(tmp_path, monkeypatch):
    from aircam import fit
    aligned, frames = recorded_tunnel_run(tmp_path, monkeypatch)
    run, fr = fit.load_run(aligned), fit.load_frames(frames)
    other = np.random.default_rng(5).uniform(2, 9, fr["v"].size)             # not this run's speeds
    with pytest.raises(ValueError, match="do not match"):
        fit.arrival_delay(run["t_st"], run["v_st"], fr["t"], other)


def test_two_runs_are_fitted_together(tmp_path, monkeypatch):
    from aircam import fit
    aligned, _ = recorded_tunnel_run(tmp_path, monkeypatch)
    one = fit.load_run(aligned)
    later = {key: (val + 300 if key.startswith("t_") else val) for key, val in one.items()}
    both = fit.join([later, one])
    assert both["t_gt"].size == 2 * one["t_gt"].size and np.all(np.diff(both["t_gt"]) > 0)


def test_aircam_tunnel_starts_the_pi_opens_the_logger_fetches_and_fits(tmp_path, monkeypatch, capsys):
    """The whole session, with the Pi (ssh, scp) and the logger (pnpm) played by stand-ins."""
    import shutil
    from aircam import tunnel
    made = {}
    calls = []

    def stand_in(cmd, input=None, **kw):
        calls.append(cmd[0] if input is None else input)
        out = ""
        if input == tunnel.START:
            out = "Measuring the rest position: keep the fan off.\n  Set-up matches the reference.\n"
        elif cmd[0] == "pnpm":                              # the logger saves a run, the Pi its frames meanwhile
            made["aligned"], made["frames"] = recorded_tunnel_run(tmp_path, monkeypatch, pi_clock=0.1)
        elif input == tunnel.NEWEST:
            out = made["frames"] + "\n"
        elif cmd[0] == "scp":
            shutil.copy(made["frames"], cmd[-1])
        return type("Done", (), {"returncode": 0, "stdout": out})()

    monkeypatch.setattr(tunnel.subprocess, "run", stand_in)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")
    monkeypatch.setattr(tunnel, "RUNS", tmp_path)
    monkeypatch.setattr(tunnel, "FRAMES", tmp_path / "fetched")
    monkeypatch.setattr(tunnel, "REMEMBER", tmp_path / "pi-address")

    assert tunnel.main(["comp0219@pi.test"]) == 0
    assert calls == [tunnel.START, "pnpm", tunnel.STOP, tunnel.NEWEST, "scp"]
    assert (tmp_path / "pi-address").read_text().strip() == "comp0219@pi.test"      # remembered for next time
    out = capsys.readouterr().out
    assert "Set-up matches the reference" in out
    assert abs(float(out.split("K = ")[1].split()[0]) - 7.2) < 0.15
    assert list((tmp_path / "fetched").glob("frames_*_matched.csv"))


def test_aircam_tunnel_without_a_pi_fits_from_the_loggers_lines(tmp_path, monkeypatch, capsys):
    from aircam import tunnel

    def stand_in(cmd, **kw):
        assert cmd[0] == "pnpm"                             # nothing is sent to a Pi it was not told about
        recorded_tunnel_run(tmp_path, monkeypatch)

    monkeypatch.setattr(tunnel.subprocess, "run", stand_in)
    monkeypatch.setattr(tunnel, "RUNS", tmp_path)
    monkeypatch.setattr(tunnel, "REMEMBER", tmp_path / "pi-address")
    assert tunnel.main([]) == 0
    out = capsys.readouterr().out
    assert "python3 track_ball.py --record" in out
    assert abs(float(out.split("K = ")[1].split(",")[0]) - 7.2) < 0.15


def test_the_tracker_itself_records_every_frame_with_a_stand_in_camera(tmp_path, monkeypatch, capsys):
    """main() end to end: a camera that hands over drawn frames, the ball at rest for a second, then 60 px along."""
    import sys
    import time
    import types
    from aircam import fit
    boot = time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))
    at_rest, moved = frame_with_ball(500, 600, 30, colour=WHITE), frame_with_ball(560, 600, 30, colour=WHITE)

    class Camera:
        n = 0

        def configure(self, config): pass
        def create_video_configuration(self, **kw): return kw
        def start(self): pass
        def stop(self): pass

        def capture_request(self):
            Camera.n += 1
            if Camera.n > 180:
                raise KeyboardInterrupt                     # Ctrl+C after 1.5 s of frames
            n = Camera.n
            return types.SimpleNamespace(
                make_array=lambda name: at_rest if n <= 150 else moved,
                get_metadata=lambda: {"SensorTimestamp": int((boot + n / 120) * 1e9)},
                release=lambda: None)

    monkeypatch.setitem(sys.modules, "picamera2", types.SimpleNamespace(Picamera2=Camera))
    monkeypatch.setattr(track_ball, "RECORD_DIR", str(tmp_path))
    monkeypatch.setattr(track_ball, "REFERENCE_FILE", str(tmp_path / "none.json"))
    monkeypatch.setattr(track_ball, "open_port", lambda: None)
    monkeypatch.setattr(sys, "argv", ["track_ball.py", "--record"])
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **kw: None, raising=False)
    track_ball.main()

    (saved,) = tmp_path.glob("frames_*.csv")
    fr = fit.load_frames(saved)
    assert len(fr["t"]) == 180 - track_ball.REST_FRAMES                     # every frame once rest is known
    assert np.allclose(np.diff(fr["t"]), 1 / 120, atol=1e-4)                # at the camera's own times
    assert abs(fr["t"][0] - time.time()) < 60                               # on the clock that tells the time
    assert abs(fr["d"][10]) < 0.1 and abs(fr["d"][-1] - 60 * fr["meta"]["mm_per_px"]) < 0.2    # 60 px along
    assert abs(fr["v"][-1] - track_ball.speed_from_shift(fr["d"][-1])) < 0.002
    assert fr["meta"]["K"] == track_ball.K and abs(fr["meta"]["mm_per_px"] - 40 / 60) < 0.02
