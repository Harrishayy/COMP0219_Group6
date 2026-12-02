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
