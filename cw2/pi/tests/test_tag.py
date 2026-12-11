"""The AprilTag reference: a nudged camera must not change the shift the speed is computed from."""
import math

import cv2
import numpy as np
import pytest

import track_ball

pytestmark = pytest.mark.skipif(not hasattr(cv2, "aruco"), reason="this OpenCV has no aruco")


def tag_image(side=150):
    aruco = cv2.aruco
    family = aruco.getPredefinedDictionary(aruco.DICT_APRILTAG_36h11)
    if hasattr(aruco, "generateImageMarker"):
        return aruco.generateImageMarker(family, track_ball.TAG_ID, side)
    return aruco.drawMarker(family, track_ball.TAG_ID, side)


def scene(dx=0.0, dy=0.0, turn_deg=0.0, zoom=1.0, about=(666, 495)):
    """A grey 1332x990 picture with the tag centred at (350, 250), as a camera nudged by (dx, dy) px, turned and
    zoomed about `about` (the picture's centre) would see it. Returns the picture and the transform used (2x3)."""
    tag = tag_image()
    big = np.full((990, 1332), 200, np.uint8)
    big[150:150 + 200, 250:250 + 200] = 255                          # the white border round the tag
    big[175:325, 275:425] = tag                                      # 150 px: a 40 mm print at ~0.27 mm/px
    M = cv2.getRotationMatrix2D(about, turn_deg, zoom)
    M[:, 2] += (dx, dy)
    moved = cv2.warpAffine(big, M, (1332, 990), flags=cv2.INTER_CUBIC, borderValue=200)
    return cv2.cvtColor(moved, cv2.COLOR_GRAY2BGR), M


def follow(f, frame, n0=0):
    """Long enough for the median of the last TAG_SMOOTH sightings to be all this picture."""
    for n in range(n0, n0 + track_ball.TAG_EVERY * (track_ball.TAG_SMOOTH + 2)):
        f.update(frame, n, 1000.0 + n / 120)


def test_the_tag_is_found_and_still_means_no_correction():
    f = track_ball.TagFollower()
    follow(f, scene()[0])
    assert f.corners is not None
    assert f.to_ref(700.0, 600.0) == pytest.approx((700.0, 600.0), abs=0.05)
    assert math.hypot(*f.moved()) < 0.05


@pytest.mark.parametrize("dx,dy", [(6, -4), (-10, 3), (0, 12)])
def test_a_nudged_camera_is_taken_back_off_the_ball(dx, dy):
    f = track_ball.TagFollower()
    follow(f, scene()[0])                                            # the zero
    frame, M = scene(dx, dy)
    follow(f, frame, 1000)
    ball = np.array([700.0, 600.0])                                  # where the ball was at the zero
    seen = M[:, :2] @ ball + M[:, 2]                                 # where the moved camera sees it
    assert np.hypot(*(seen - ball)) > 1                              # the nudge alone moves it
    back = f.to_ref(*seen)
    assert np.hypot(back[0] - ball[0], back[1] - ball[1]) < 0.5      # the tag takes it back (0.5 px ~ 0.13 mm)


def test_a_tag_that_turns_on_the_spot_does_not_move_the_ball():
    """11 Dec run 125335: a turn read off the 40 mm tag, magnified ~570 px down at the ball, put the ball ~4 px off
    its rest (0.8 m/s, fan off). Only the tag's shift is used now, so a tag turning about its own centre (a tilt
    misread, or the crossbar twisting) leaves the ball where it is."""
    f = track_ball.TagFollower()
    follow(f, scene()[0])
    follow(f, scene(turn_deg=1.0, about=(350, 250))[0], 1000)
    back = f.to_ref(700.0, 800.0)
    assert np.hypot(back[0] - 700.0, back[1] - 800.0) < 0.3


def test_a_lost_tag_keeps_its_last_correction_and_says_so():
    f = track_ball.TagFollower()
    follow(f, scene()[0])
    frame, M = scene(5, 0)
    follow(f, frame, 1000)
    held = f.to_ref(700.0, 600.0)
    blank = np.full((990, 1332, 3), 200, np.uint8)
    for n in range(2000, 2000 + 120 * 3):
        f.update(blank, n, 1000.0 + n / 120)
    assert f.to_ref(700.0, 600.0) == held
    assert "LOST" in f.state(1000.0 + 2360 / 120)


def test_zero_makes_the_tag_s_place_the_new_reference():
    f = track_ball.TagFollower()
    follow(f, scene()[0])
    follow(f, scene(5, 0)[0], 1000)
    f.reset()
    follow(f, scene(5, 0)[0], 2000)
    assert f.to_ref(700.0, 600.0) == pytest.approx((700.0, 600.0), abs=0.05)


def test_frames_row_with_the_tag():
    row = track_ball.frame_row(1.5, (10.0, 20.0, 5.0), 3.25, 6.5, 0.41, (9.0, 19.5), (1.0, 0.5)).strip().split(",")
    assert row == ["1.500000", "9.00", "19.50", "5.00", "3.250", "6.500", "0.410", "10.00", "20.00", "1.00", "0.50"]
    lost = track_ball.frame_row(1.5, None, 0, 6.5, 0.41, None, (1.0, 0.5)).strip().split(",")
    assert len(lost) == 11 and lost[-2:] == ["1.00", "0.50"]
    off = track_ball.frame_row(1.5, None, 0, 6.5, 0.41).strip().split(",")
    assert len(off) == 11


def test_a_wobbling_tag_does_not_wobble_the_ball():
    """A still camera whose tag reads +-1.5 px from sighting to sighting (seen on the Pi, 11 Dec): the median keeps
    the ball's correction well under that."""
    rng = np.random.default_rng(0)
    f = track_ball.TagFollower()
    follow(f, scene()[0])
    errs = []
    for k in range(40):
        frame = scene(*rng.uniform(-1.5, 1.5, 2))[0]
        for n in range(3000 + k * track_ball.TAG_EVERY, 3000 + (k + 1) * track_ball.TAG_EVERY):
            f.update(frame, n, 1100.0 + n / 120)
        errs.append(np.hypot(*(np.array(f.to_ref(700.0, 600.0)) - (700.0, 600.0))))
    assert np.median(errs) < 0.6 and max(errs) < 1.2
