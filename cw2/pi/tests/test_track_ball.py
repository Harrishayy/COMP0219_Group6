"""track_ball.py: the ball is found where it was drawn, and the speed matches the calibration map aircam fits."""
import cv2
import numpy as np
import pytest

import track_ball
from aircam.models import Pendulum

ORANGE = (0, 140, 255)      # B, G, R: hue 16 in OpenCV's HSV
WHITE = (235, 235, 235)


@pytest.fixture
def white(monkeypatch):
    """The range the white ball used until 10 Dec 2026 (calibration.json now holds the orange ball's)."""
    monkeypatch.setattr(track_ball, "LOWER", (0, 0, 95))
    monkeypatch.setattr(track_ball, "UPPER", (179, 70, 255))


def frame_with_ball(x, y, r, colour=ORANGE, seed=0):
    """A dark, noisy 1332x990 frame with a ball drawn at (x, y), anti-aliased to a sixteenth of a pixel."""
    rng = np.random.default_rng(seed)
    img = np.clip(rng.normal(40, 6, (990, 1332, 3)), 0, 255).astype(np.uint8)
    cv2.circle(img, (round(x * 16), round(y * 16)), round(r * 16), colour, -1, cv2.LINE_AA, shift=4)
    return img


@pytest.mark.parametrize("x,y,r", [(412.3, 287.6, 30.0), (900.8, 640.2, 18.0), (60.5, 930.25, 24.0)])
def test_finds_an_orange_ball_with_the_default_range(x, y, r):
    bx, by, br = track_ball.find_ball(frame_with_ball(x, y, r))
    assert abs(bx - x) < 0.3 and abs(by - y) < 0.3
    assert abs(br - r) < 2.0                    # the demo's wider colour range takes in 1.5 px of the smoothed edge


def test_no_ball_is_none():
    assert track_ball.find_ball(frame_with_ball(-100, -100, 20)) is None


def test_takes_the_ball_not_a_smaller_speck():
    img = frame_with_ball(500, 400, 25)
    cv2.circle(img, (200, 200), 6, ORANGE, -1)
    bx, by, _ = track_ball.find_ball(img)
    assert abs(bx - 500) < 0.5 and abs(by - 400) < 0.5


@pytest.mark.parametrize("x,y,r", [(700.4, 300.7, 22.0), (412.3, 287.6, 30.0)])
def test_finds_a_white_ball_with_the_white_range(white, x, y, r):
    bx, by, br = track_ball.find_ball(frame_with_ball(x, y, r, colour=WHITE))
    assert abs(bx - x) < 0.3 and abs(by - y) < 0.3
    assert abs(br - r) < 1.5


def test_white_range_ignores_an_orange_ball(white):
    assert track_ball.find_ball(frame_with_ball(500, 400, 25, colour=ORANGE)) is None


def test_default_range_ignores_a_white_ball():
    assert track_ball.find_ball(frame_with_ball(500, 400, 25, colour=WHITE)) is None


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


def tracker_law():
    """The map track_ball.py runs with, as aircam's models.Pendulum."""
    return Pendulum(k=track_ball.K, arm_mm=track_ball.ARM_MM, beta=track_ball.BETA, cd_re=track_ball.CD_FROM_RE,
                    cd_ref=track_ball.CD_REF, ball_mm=track_ball.BALL_MM)


# The rig the recorded runs below come from: not the tracker's defaults, so the fit has something to find
TRUE_K, TRUE_ARM = 10.8, 128.0


def test_speed_matches_the_map_that_aircam_fit_fits():
    pendulum = tracker_law()
    for shift_mm in [0.0, 1.0, 10.0, 60.0, 130.0, 250.0, 400.0]:
        assert track_ball.speed_from_shift(shift_mm) == pytest.approx(float(pendulum.speed(shift_mm)), abs=1e-9)


def test_speed_covers_the_demo_range():
    pendulum = tracker_law()
    for v in [2.0, 5.0, 10.0]:
        assert track_ball.speed_from_shift(float(pendulum.reading(v))) == pytest.approx(v, rel=1e-6)


# ---------------------------------------------------------------- --record, and the fit from its frames file

def recorded_tunnel_run(tmp_path, monkeypatch, pi_clock=0.0, truth_hz=4.0):
    """The demo in a tunnel, as the files it leaves: the logger's two CSVs on the laptop, and the frames file
    track_ball.py --record writes on the Pi. The rig is really TRUE_K, TRUE_ARM; the tracker ran with its defaults.
    The truth lags 0.4 s, lines take 15 ms to arrive, and the Pi's clock is pi_clock seconds off the laptop's."""
    import csv
    from aircam import demo
    monkeypatch.setattr(track_ball, "RECORD_DIR", str(tmp_path / "pi"))
    rng = np.random.default_rng(1)
    t, v = demo.profile(full=9.0)
    t0 = 1.8e9
    tf = np.arange(0, t[-1], 1 / 120)                                        # the camera's frames
    rig = Pendulum(k=TRUE_K, arm_mm=TRUE_ARM, beta=track_ball.BETA, cd_re=True)
    d = np.abs(rig.reading(np.interp(tf, t, v)) + rng.normal(0, 0.05, tf.size))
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
    assert fr["meta"]["K"] == pytest.approx(track_ball.K, abs=1e-4) and fr["meta"]["ARM_MM"] == track_ball.ARM_MM
    assert fr["meta"]["BETA"] == track_ball.BETA and fr["meta"]["CD_RE"] == 1
    assert np.isnan(fr["d"]).sum() in (59, 60)                               # the half second without the ball
    run = fit.load_run(aligned)
    sync = fit.arrival_delay(run["t_st"], run["v_st"], fr["t"], fr["v"])
    assert abs(sync["delay"] - (0.015 - pi_clock)) < 0.006                   # within a line or so
    assert sync["by_shape"] == (abs(pi_clock) > 2)

    cli.main(["fit", aligned, "--frames", frames])                           # no --k, no --arm
    out = capsys.readouterr().out
    k = float(out.split("--set k=")[1].split()[0])
    arm = float(out.split(" arm_mm=")[1].split()[0])
    assert abs(k - TRUE_K) < 0.2 and abs(arm - TRUE_ARM) < 6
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
    assert abs(float(out.split("--set k=")[1].split()[0]) - TRUE_K) < 0.2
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
    assert abs(float(out.split("--set k=")[1].split()[0]) - TRUE_K) < 0.2


def test_the_tracker_itself_records_every_frame_with_a_stand_in_camera(tmp_path, monkeypatch, capsys):
    """main() end to end: a camera that hands over drawn frames, the ball at rest for a second, then 60 px along."""
    import sys
    import time
    import types
    from aircam import fit
    boot = time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))
    at_rest, moved = frame_with_ball(500, 600, 30), frame_with_ball(560, 600, 30)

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
    assert fr["meta"]["K"] == track_ball.K and abs(fr["meta"]["mm_per_px"] - 40 / (2 * track_ball.find_ball(at_rest)[2])) < 0.005


def test_line_is_speed_comma_uncertainty():
    """The TAs' pi_serial_cable format, read by Wind Tunnel Logger 1.1.0: exactly two numbers, speed first."""
    assert track_ball.line(5.2374, 0.0841) == b"5.237,0.084\n"
    assert track_ball.line(-0.012, 0.03) == b"-0.012,0.030\n"          # a negative speed at rest is kept
    assert track_ball.line(3.0, -1e-9) == b"3.000,0.000\n"             # never a negative uncertainty (a bad line)
    assert track_ball.line(4.0, float("nan")) == b"4.000,0.000\n"      # nan is a bad line for the logger too
    assert track_ball.line(float("inf"), 0.1) == b"0.000,0.100\n"


def test_uncertainty_adds_scatter_and_calibration(monkeypatch):
    monkeypatch.setattr(track_ball, "CAL_REL", 0.05)
    assert track_ball.uncertainty([6.0], 6.0) == pytest.approx(0.3)            # one reading: calibration only
    steady = [6.0, 6.0, 6.0, 6.0]
    flutter = [5.6, 6.4, 5.6, 6.4]                                              # sd 0.4
    assert track_ball.uncertainty(steady, 6.0) == pytest.approx(0.3)
    assert track_ball.uncertainty(flutter, 6.0) == pytest.approx(0.5)           # sqrt(0.4^2 + 0.3^2)


def test_frames_file_keeps_its_columns_with_the_uncertainty_added():
    """aircam fit reads the frames file by position: the uncertainty is a new last column, after the speed."""
    row = track_ball.frame_row(1.5, (10.0, 20.0, 5.0), 3.25, 6.5, 0.41).strip().split(",")
    assert row[:7] == ["1.500000", "10.00", "20.00", "5.00", "3.250", "6.500", "0.410"]
    assert row[7:] == ["10.00", "20.00", "", ""]                  # raw position; tag columns empty (tag off)
    assert track_ball.frame_row(1.5, None, 0.0, 6.5, 0.41).strip().split(",")[5:7] == ["6.500", "0.410"]


# ---------------------------------------------------------------- the law, against the CAD notes (9 Dec 2026)

def test_the_physics_gives_the_cad_notes_numbers(monkeypatch):
    monkeypatch.setattr(track_ball, "K", 9.11)          # the notes' K' (weight moment, Cd 0.47), not the fitted one in use
    assert track_ball.drag_coefficient(2.0) == pytest.approx(0.39, abs=0.005)
    assert track_ball.drag_coefficient(10.0) == pytest.approx(0.47, abs=0.005)
    law = tracker_law()
    for v, deg in [(2, 3.4), (3, 7.9), (4, 14.1), (6, 29.6), (8, 44.5), (10, 56.0)]:   # their steady angles
        assert np.degrees(float(law.theta(law.reading(v)))) == pytest.approx(deg, abs=0.1)


def test_one_fixed_cd_reads_2_m_s_low_as_the_notes_say():
    law = tracker_law()
    fixed = Pendulum(k=law.k, arm_mm=law.arm_mm, beta=law.beta)            # Cd 0.47 at every speed
    assert float(fixed.speed(law.reading(2.0))) == pytest.approx(1.88, abs=0.02)


def test_the_full_law_without_straw_or_drag_curve_is_the_plain_one():
    plain, full = Pendulum(k=8.6, arm_mm=150.0), Pendulum(k=8.6, arm_mm=150.0, beta=0.0, cd_re=False)
    d = np.linspace(0, 250, 30)
    assert np.allclose(plain.speed(d), full.speed(d))
    law = tracker_law()
    v = np.linspace(1.0, 12.0, 23)
    assert np.allclose(law.speed(law.reading(v)), v, rtol=1e-6)            # reading() inverts speed()
    assert np.allclose(law.dreading_dv(v)[1:-1], np.gradient(law.reading(v), v)[1:-1], rtol=0.02)   # inside


def test_calibration_file_sets_the_values_and_set_changes_one_line(tmp_path, monkeypatch):
    import json, shutil
    cal = tmp_path / "calibration.json"
    shutil.copy(track_ball.CALIBRATION_FILE, cal)
    for key in track_ball.CALIBRATED:                      # put the repo's values back after the test
        monkeypatch.setattr(track_ball, key, getattr(track_ball, key))
    before = cal.read_text().splitlines()
    track_ball.set_calibration(["k=10.5", "Mm_Per_Px=0.155", "lower=0,0,90", "note=test"], cal)
    track_ball.load_calibration(cal)
    assert track_ball.K == 10.5 and track_ball.MM_PER_PX == 0.155 and track_ball.LOWER == (0, 0, 90)
    after = cal.read_text().splitlines()
    assert len(after) == len(before)                        # one key per line, so git shows only what changed
    assert sum(a != b for a, b in zip(before, after)) == 5  # updated, note, K, MM_PER_PX, LOWER
    track_ball.set_calibration(["mm_per_px=none"], cal)
    assert json.loads(cal.read_text())["MM_PER_PX"] is None
    with pytest.raises(SystemExit):
        track_ball.set_calibration(["focal=3"], cal)


def test_a_running_tracker_takes_a_new_calibration_without_restarting(tmp_path, monkeypatch):
    """session.py's Apply (or --set) rewrites calibration.json mid-run: within a second the tracker uses the new K
    and MM_PER_PX, and notes them in the frames file before the rows they apply to."""
    import shutil
    import sys
    import time
    import types
    from runfiles import Frames
    for key in track_ball.CALIBRATED:
        monkeypatch.setattr(track_ball, key, getattr(track_ball, key))
    cal = tmp_path / "calibration.json"
    shutil.copy(track_ball.CALIBRATION_FILE, cal)
    boot = time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))
    at_rest, moved = frame_with_ball(500, 600, 30), frame_with_ball(560, 600, 30)
    state = {"changed": None}

    class Camera:
        n = 0

        def configure(self, config): pass
        def create_video_configuration(self, **kw): return kw
        def start(self): pass
        def stop(self): pass

        def capture_request(self):
            Camera.n += 1
            n = Camera.n
            time.sleep(1 / 240)
            if n == 200:
                track_ball.set_calibration(["k=12.5", "mm_per_px=0.5"], cal)
                state["changed"] = time.time()
            if state["changed"] and time.time() - state["changed"] > 2.5:
                raise KeyboardInterrupt
            return types.SimpleNamespace(
                make_array=lambda name: at_rest if n <= 150 else moved,
                get_metadata=lambda: {"SensorTimestamp": int((boot + n / 120) * 1e9)},
                release=lambda: None)

    monkeypatch.setitem(sys.modules, "picamera2", types.SimpleNamespace(Picamera2=Camera))
    monkeypatch.setattr(track_ball, "RECORD_DIR", str(tmp_path))
    monkeypatch.setattr(track_ball, "REFERENCE_FILE", str(tmp_path / "none.json"))
    monkeypatch.setattr(track_ball, "open_port", lambda: None)
    monkeypatch.setattr(sys, "argv", ["track_ball.py", "--record", "--calibration", str(cal)])
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **kw: None, raising=False)
    track_ball.main()

    (saved,) = tmp_path.glob("frames_*.csv")
    headers = [line for line in saved.read_text().splitlines() if line.startswith("# track_ball")]
    assert len(headers) == 2 and "K=12.5" in headers[1] and "mm_per_px=0.50000" in headers[1]
    f = Frames([saved])
    f.read()
    assert f.scale[0] == pytest.approx(40 / (2 * track_ball.find_ball(at_rest)[2]), abs=0.005) and f.scale[-1] == 0.5       # rows follow their header
    assert abs(f.v[-1] - track_ball.speed_from_shift(60 * 0.5)) < 0.02               # sent with the new values


def test_a_new_file_never_replaces_an_old_one(tmp_path):
    first = track_ball.new_file(str(tmp_path / "frames_x.csv"))
    first.write("old\n")
    first.close()
    second = track_ball.new_file(str(tmp_path / "frames_x.csv"))
    assert second.name.endswith("frames_x_2.csv")
    second.close()
    assert (tmp_path / "frames_x.csv").read_text() == "old\n"


def test_zero_measures_the_rest_again_where_the_ball_now_hangs(tmp_path, monkeypatch, capsys):
    """The Zero button (SIGUSR1, or R): the ball settles 60 px off its old rest, reads a speed though it is still;
    after a zero it reads 0 again, and the frames file gets a new # track_ball line with the new rest."""
    import sys
    import time
    import types
    boot = time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))
    at_rest, settled = frame_with_ball(500, 600, 30), frame_with_ball(560, 600, 30)

    class Camera:
        n = 0

        def configure(self, config): pass
        def create_video_configuration(self, **kw): return kw
        def start(self): pass
        def stop(self): pass

        def capture_request(self):
            Camera.n += 1
            n = Camera.n
            if n == 200:
                track_ball.zero_request["now"] = True       # what the SIGUSR1 handler does
            if n > 360:
                raise KeyboardInterrupt
            return types.SimpleNamespace(
                make_array=lambda name: at_rest if n <= 150 else settled,
                get_metadata=lambda: {"SensorTimestamp": int((boot + n / 120) * 1e9)},
                release=lambda: None)

    monkeypatch.setitem(sys.modules, "picamera2", types.SimpleNamespace(Picamera2=Camera))
    monkeypatch.setattr(track_ball, "RECORD_DIR", str(tmp_path))
    monkeypatch.setattr(track_ball, "REFERENCE_FILE", str(tmp_path / "none.json"))
    monkeypatch.setattr(track_ball, "open_port", lambda: None)
    preview = tmp_path / "preview.jpg"
    (tmp_path / "preview.jpg.on").touch()                   # the page's Live video switch, on
    monkeypatch.setattr(sys, "argv", ["track_ball.py", "--record", "--no-video", "--preview", str(preview)])
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **kw: None, raising=False)
    track_ball.main()

    out = capsys.readouterr().out
    assert (tmp_path / "preview_lock.jpg").stat().st_size > 1000 and preview.stat().st_size > 1000
    assert not list(tmp_path.glob("video_*"))               # --no-video: the frames file only
    assert "Zero: measuring the rest position again" in out and out.count("Zeroed:") == 2
    (saved,) = tmp_path.glob("frames_*.csv")
    text = saved.read_text()
    headers = [line for line in text.splitlines() if line.startswith("# track_ball")]
    assert len(headers) == 2 and "rest_x=500" in headers[0] and "rest_x=560" in headers[1]
    rows = [line.split(",") for line in text.splitlines() if line[:1].isdigit()]
    assert float(rows[40][5]) > 1.0                         # settled off the old rest: a false speed
    assert abs(float(rows[-1][5])) < 0.05                   # after the zero: still reads ~0


def test_a_click_on_the_ball_in_the_page_picks_its_colour_and_locks_on(tmp_path, monkeypatch, capsys):
    """session.py's picture: a blue ball the orange range can't see is found once it is clicked (SIGUSR2 + the
    .pick file); the tracker takes its colour there, measures the rest and zeroes."""
    import json
    import sys
    import time
    import types
    boot = time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))
    blue = frame_with_ball(666, 495, 30, colour=(200, 90, 30))
    preview = tmp_path / "preview.jpg"
    (tmp_path / "preview.jpg.pick").write_text(json.dumps({"fx": 0.5, "fy": 0.5}))

    class Camera:
        n = 0

        def configure(self, config): pass
        def create_video_configuration(self, **kw): return kw
        def start(self): pass
        def stop(self): pass

        def capture_request(self):
            Camera.n += 1
            if Camera.n == 30:
                track_ball.pick_request["now"] = True       # what the SIGUSR2 handler does
            if Camera.n > 200:
                raise KeyboardInterrupt
            return types.SimpleNamespace(make_array=lambda name: blue,
                                         get_metadata=lambda: {"SensorTimestamp": int((boot + Camera.n / 120) * 1e9)},
                                         release=lambda: None)

    monkeypatch.setitem(sys.modules, "picamera2", types.SimpleNamespace(Picamera2=Camera))
    monkeypatch.setattr(track_ball, "RECORD_DIR", str(tmp_path))
    monkeypatch.setattr(track_ball, "REFERENCE_FILE", str(tmp_path / "none.json"))
    monkeypatch.setattr(track_ball, "open_port", lambda: None)
    monkeypatch.setattr(track_ball, "LOWER", track_ball.LOWER)
    monkeypatch.setattr(track_ball, "UPPER", track_ball.UPPER)
    monkeypatch.setattr(sys, "argv", ["track_ball.py", "--preview", str(preview)])
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **kw: None, raising=False)
    track_ball.main()

    out = capsys.readouterr().out
    assert preview.stat().st_size > 1000                    # the picture to click on, before any lock
    assert "Picked the ball at (666, 495) px" in out and "--set lower=" in out
    assert "Zeroed: the ball stayed within" in out
    assert (tmp_path / "preview_lock.jpg").exists()


def test_the_speed_curve_is_off_by_default_keeps_zero_and_holds_outside_the_range(monkeypatch):
    monkeypatch.setattr(track_ball, "CORR", None)
    assert track_ball.correct(7.3) == 7.3
    c = (1.0, 0.01, 0.002)
    assert track_ball.correct(0.0, c) == 0.0
    assert abs(track_ball.correct(6.0, c) - 6.0) < 1e-12                     # x = 0 at 6 m/s: g alone
    assert abs(track_ball.correct(10.0, c) - 10.0 * (1 + 0.04 + 0.032)) < 1e-12
    assert abs(track_ball.correct(20.0, c) / 20.0 - track_ball.correct(11.0, c) / 11.0) < 1e-12   # held past 11
    arr = track_ball.correct(np.array([0.0, 6.0, 10.0]), c)
    assert arr.shape == (3,) and arr[1] == 6.0
    monkeypatch.setattr(track_ball, "CORR", c)
    assert track_ball.correct(10.0) > 10.0                                   # the file's curve when none is given
