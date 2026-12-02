"""Track the ping pong ball with the Pi camera, and stream the airspeed 200 times a second.

Start it with the fan OFF: for its first second it measures where the ball hangs in still air (the rest position).

    python3 track_ball.py           # stream to the laptop; prints a status line every second (Ctrl+C stops)
    python3 track_ball.py --show    # also show what the camera sees: for setting up, not for scored runs

In the --show window: click the ball to take its colour, press R to measure the rest position again, Q to quit.

Each frame goes through the steps from the course (week 6 lab script 3.2, lectures 6 and 7):
  1. Picamera2 gives a colour frame: 1332x990 at 120 fps, the lab's fastest full-view mode.
  2. find_ball(): Gaussian blur -> HSV -> cv2.inRange keeps the ball's colour -> erode and dilate clean the mask
     -> cv2.findContours -> the biggest blob is the ball -> its centre from cv2.moments. Only a small window round
     the ball is searched each frame; if the ball is lost, a half-size copy of the whole frame (cv2.pyrDown).
  3. speed_from_shift(): how far the ball is from rest, pixels -> mm (the ball is 40 mm across) -> the straw's
     angle -> m/s.
  4. send_at_200hz() sends the latest speed every 5 ms. The camera gives 120 readings a second and the brief asks
     for 200 lines a second, so each reading is held until the next one arrives (zero-order hold: no added delay).
"""
import argparse
import math
import statistics
import sys
import threading
import time

import cv2
import numpy as np

# ==================================================================== settings: edit these
# Camera
FRAME_SIZE = (1332, 990)    # the HQ camera's 120 fps mode (week 6 lab, script 3.1)
FPS = 120
EXPOSURE_US = 8000          # fixed, so the ball's colour stays put; 8000 is the most a 120 fps frame allows
GAIN = 16.0                 # higher is brighter but noisier; with a lamp on the ball, lower both

# The ball's colour in HSV (OpenCV's ranges: H 0-179, S 0-255, V 0-255). Click the ball with --show to measure it.
LOWER = (0, 0, 180)         # a white ball on a dark background: bright, with little colour
UPPER = (179, 60, 255)
# For an orange ball:  LOWER = (5, 100, 100)  and  UPPER = (25, 255, 255)
MIN_AREA = 50               # pixels: a smaller blob is noise, not the ball

# The pendulum. K and ARM_MM are the calibration: fit them from a tunnel run (./aircam fit) and put them here.
BALL_MM = 40.0              # the ball's diameter, which turns pixels into mm
ARM_MM = 150.0              # hinge to ball centre
K = 8.6                     # m/s with the straw at 45 degrees: speed = K * sqrt(tan(angle))
REST_FRAMES = 120           # frames averaged for the rest position (1 s)

# Output, as the Wind Tunnel Logger reads it: one number per line
PORT = "/dev/ttyAMA0"       # the Pi's serial pins, to the laptop through the USB-UART adapter
BAUD = 115200
OUTPUT_HZ = 200

# The --show window: every 6th frame (20 fps) at a third of full size. Drawing more makes the camera skip frames.
SHOW_EVERY = 6
SHOW_SCALE = 3
# ====================================================================

KERNEL = np.ones((3, 3), np.uint8)
latest = {"speed": 0.0}     # written by the camera loop, read by send_at_200hz
preview = {"hsv": None}     # the last frame shown in the window, for clicks


def find_ball(bgr):
    """Return the ball's centre and radius in pixels, (x, y, r), or None if it is not in the image."""
    blur = cv2.GaussianBlur(bgr, (5, 5), 0)                  # smooth away pixel noise (lecture 7)
    hsv = cv2.cvtColor(blur, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(LOWER, np.uint8), np.array(UPPER, np.uint8))   # the ball's colour -> 255
    mask = cv2.erode(mask, KERNEL)                           # remove specks
    mask = cv2.dilate(mask, KERNEL)                          # grow the ball back to its size
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    blob = max(contours, key=cv2.contourArea)                # the biggest patch of the colour
    area = cv2.contourArea(blob)
    if area < MIN_AREA:
        return None
    m = cv2.moments(blob)
    return m["m10"] / m["m00"], m["m01"] / m["m00"], math.sqrt(area / math.pi)


def speed_from_shift(shift_mm):
    """Airspeed (m/s) from how far the ball has moved from rest (mm).

    The drag and the ball's weight balance about the hinge, so tan(angle) = drag / weight. Drag grows with speed
    squared, so speed = K * sqrt(tan(angle)). A ball on an arm of ARM_MM that turns by an angle moves
    2 * ARM_MM * sin(angle / 2) in a straight line, which gives the angle from the shift."""
    s = min(shift_mm / (2 * ARM_MM), math.sin(math.radians(40)))     # stop at 80 degrees
    angle = 2 * math.asin(s)
    return K * math.sqrt(math.tan(angle))


def send_at_200hz(port):
    """Write the latest speed to the serial port OUTPUT_HZ times a second, on a fixed schedule."""
    period = 1.0 / OUTPUT_HZ
    next_time = time.perf_counter()
    while True:
        try:
            port.write(f"{latest['speed']:.3f}\n".encode())
        except Exception:                                    # a full buffer or a loose cable must not stop it
            pass
        next_time += period
        time.sleep(max(0.0, next_time - time.perf_counter()))


def open_port():
    try:
        import serial
        return serial.Serial(PORT, BAUD, write_timeout=0.05)
    except Exception as e:
        print(f"NOT STREAMING: cannot open {PORT} ({e}). Tracking anyway.")
        return None


def on_click(event, x, y, flags, param):
    """Click the ball in the --show window to take its colour from the pixels under the mouse."""
    global LOWER, UPPER
    hsv = preview["hsv"]
    if event != cv2.EVENT_LBUTTONDOWN or hsv is None or x >= hsv.shape[1]:
        return
    patch = hsv[max(y - 2, 0):y + 3, max(x - 2, 0):x + 3].reshape(-1, 3)
    h, s, v = (int(c) for c in np.median(patch, axis=0))
    if s < 60:      # white or grey: keep what is bright, whatever its hue
        LOWER, UPPER = (0, 0, max(v - 60, 0)), (179, 70, 255)
    else:           # coloured: keep this hue, +-10
        LOWER, UPPER = (max(h - 10, 0), max(s - 80, 40), max(v - 80, 40)), (min(h + 10, 179), 255, 255)
    print(f"Clicked HSV ({h}, {s}, {v}). Now LOWER = {LOWER}, UPPER = {UPPER}: put them in the settings to keep them.")


def draw(frame, ball, rest, box, text):
    """Show the frame (with the tracking drawn on it) beside the colour mask."""
    small = cv2.resize(frame, (frame.shape[1] // SHOW_SCALE, frame.shape[0] // SHOW_SCALE))
    preview["hsv"] = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(preview["hsv"], np.array(LOWER, np.uint8), np.array(UPPER, np.uint8))

    def p(x, y):
        return int(x / SHOW_SCALE), int(y / SHOW_SCALE)

    cv2.rectangle(small, p(box[0], box[1]), p(box[2], box[3]), (0, 255, 255), 1)          # yellow: searched here
    if rest:
        cv2.drawMarker(small, p(rest[0], rest[1]), (255, 0, 0), cv2.MARKER_CROSS, 14, 2)   # blue: rest
    if ball:
        cv2.circle(small, p(ball[0], ball[1]), max(int(ball[2] / SHOW_SCALE), 2), (0, 255, 0), 2)  # green: ball
        if rest:
            cv2.line(small, p(rest[0], rest[1]), p(ball[0], ball[1]), (0, 255, 0), 1)
    cv2.putText(small, text, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
    cv2.imshow("track_ball", np.hstack([small, cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)]))


def main():
    parser = argparse.ArgumentParser(description="Track the ball and stream the airspeed at 200 Hz.")
    parser.add_argument("--show", action="store_true", help="show the camera, the colour mask and the tracking")
    args = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)              # status lines appear at once, even in a log file

    from picamera2 import Picamera2                          # only on the Pi
    cam = Picamera2()
    frame_us = int(1_000_000 / FPS)
    cam.configure(cam.create_video_configuration(
        main={"size": FRAME_SIZE, "format": "RGB888"},       # B, G, R order, as OpenCV expects
        sensor={"output_size": FRAME_SIZE, "bit_depth": 10},  # the 10-bit mode is the 120 fps one
        controls={"FrameDurationLimits": (frame_us, frame_us), "AeEnable": False,
                  "ExposureTime": EXPOSURE_US, "AnalogueGain": GAIN,
                  "NoiseReductionMode": 0}))                 # off: otherwise each frame is blended with the last
    cam.start()

    port = open_port()
    if port:
        threading.Thread(target=send_at_200hz, args=(port,), daemon=True).start()
        print(f"Streaming to {PORT} at {OUTPUT_HZ} lines a second.")
    if args.show:
        cv2.namedWindow("track_ball")
        cv2.setMouseCallback("track_ball", on_click)

    ball = rest = None
    rest_samples, mm_per_px, shift_mm = [], 0.0, 0.0
    last_ts, n, found, skipped, proc_ms, speeds = None, 0, 0, 0, [], []
    t_status = time.time()
    print("Measuring the rest position: keep the fan off.")
    try:
        while True:
            request = cam.capture_request()
            frame = request.make_array("main")
            ts = request.get_metadata()["SensorTimestamp"]   # when the frame was taken, in ns
            request.release()
            if last_ts is not None:                          # a gap of more than one frame time = skipped frames
                skipped += max(round((ts - last_ts) * FPS / 1e9) - 1, 0)
            last_ts = ts

            start = time.perf_counter()
            box = (0, 0, frame.shape[1], frame.shape[0])
            if ball is None:
                # Lost: look in a half-size copy (lecture 7's image pyramid). The whole frame at full size takes
                # ~10 ms on the Pi 5, more than the 8.3 ms between frames; half size takes a quarter of that.
                rough = find_ball(cv2.pyrDown(frame))
                ball = None if rough is None else (2 * rough[0], 2 * rough[1], 2 * rough[2])
            if ball is not None:
                # Look closely, at full size, round where the ball was: ~0.4 ms on the Pi 5.
                half = int(3 * ball[2]) + 20
                box = (max(int(ball[0]) - half, 0), max(int(ball[1]) - half, 0),
                       int(ball[0]) + half, int(ball[1]) + half)
                hit = find_ball(frame[box[1]:box[3], box[0]:box[2]])
                ball = None if hit is None else (hit[0] + box[0], hit[1] + box[1], hit[2])

            if ball and rest is None:                        # still measuring where the ball rests
                rest_samples.append(ball)
                if len(rest_samples) == REST_FRAMES:
                    rest = tuple(statistics.median(b[i] for b in rest_samples) for i in range(3))
                    mm_per_px = BALL_MM / (2 * rest[2])
                    print(f"Rest position: ({rest[0]:.1f}, {rest[1]:.1f}) px. The ball is {2 * rest[2]:.1f} px "
                          f"across, so 1 px = {mm_per_px:.3f} mm. Tracking.")
            elif ball:
                shift_mm = math.hypot(ball[0] - rest[0], ball[1] - rest[1]) * mm_per_px
                latest["speed"] = speed_from_shift(shift_mm)
            # When the ball is lost, the last speed is held.
            proc_ms.append((time.perf_counter() - start) * 1000)
            n += 1
            found += ball is not None
            speeds.append(latest["speed"])

            status = (f"{latest['speed']:5.2f} m/s  shift {shift_mm:5.1f} mm" if rest else "measuring rest")
            if args.show and n % SHOW_EVERY == 0:
                draw(frame, ball, rest, box, status)
                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                if key == ord("r"):
                    rest, rest_samples, latest["speed"], shift_mm = None, [], 0.0, 0.0
                    print("Measuring the rest position again: keep the fan off.")

            dt = time.time() - t_status
            if dt >= 1:
                print(f"{status}  sd {statistics.pstdev(speeds):.2f} m/s | {n / dt:3.0f} frames/s, "
                      f"skipped {skipped}, {statistics.median(proc_ms):.2f} ms each, ball in {100 * found / n:3.0f} %")
                if found == 0:
                    print("  No ball found: check LOWER and UPPER (run with --show and click the ball).")
                t_status, n, found, skipped, proc_ms, speeds = time.time(), 0, 0, 0, [], []
    except KeyboardInterrupt:                                # Ctrl+C
        pass
    cam.stop()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
