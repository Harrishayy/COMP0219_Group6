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


def test_speed_matches_the_map_that_aircam_fit_fits():
    pendulum = Pendulum(k=track_ball.K, arm_mm=track_ball.ARM_MM)
    for shift_mm in [0.0, 1.0, 10.0, 60.0, 130.0, 250.0, 400.0]:
        assert track_ball.speed_from_shift(shift_mm) == pytest.approx(float(pendulum.speed(shift_mm)), abs=1e-9)


def test_speed_covers_the_demo_range():
    pendulum = Pendulum(k=track_ball.K, arm_mm=track_ball.ARM_MM)
    for v in [2.0, 5.0, 10.0]:
        assert track_ball.speed_from_shift(float(pendulum.reading(v))) == pytest.approx(v, rel=1e-6)
