#!/usr/bin/env python3
"""The tunnel's true speed, read on the Pi: the VDAS box (AFA5 DP cell) plugged into the Pi's USB.

session.py's Start run runs it beside track_ball.py --record, so the frames and the truth are on the same clock and
line up with no lag. By hand:

    python3 -u vdas_log.py                  # fan off: zeroes for 5 s, then records run_<date>_<time>_aligned.csv

Protocol as the Wind Tunnel Logger's vdas_afa5.py: 64-byte HID reports, device id 1 = AFA5, instance = cell,
2-byte big-endian sign-magnitude Pa; a keep-alive [0, 1] every 0.6 s keeps it streaming. Speed = sqrt(2|dp|/rho)
after the fan-off zero, as the logger does. Needs read/write on /dev/hidraw* (the udev rule in ../README.md).
"""
import argparse
import csv
import glob
import math
import os
import select
import signal
import time
from pathlib import Path

RUNS = Path.home() / "track_ball_runs"


def find_vdas():
    for p in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        if "1781" in Path(p, "device", "uevent").read_text().upper():
            return "/dev/" + os.path.basename(p)
    raise SystemExit("VDAS box not found on USB")


def record(a):
    rho = a.p / (287.05 * (a.t + 273.15))
    dev = find_vdas()
    try:
        fd = os.open(dev, os.O_RDWR)
    except PermissionError:
        raise SystemExit(f"no access to {dev}: sudo chmod a+rw {dev} (or add the udev rule)")
    RUNS.mkdir(exist_ok=True)
    path = RUNS / time.strftime("run_%Y%m%d_%H%M%S_aligned.csv")
    n_try = 1
    while True:                                 # never over an old run's file
        try:
            f = open(path, "x", newline="")
            break
        except FileExistsError:
            n_try += 1
            path = RUNS / time.strftime(f"run_%Y%m%d_%H%M%S_{n_try}_aligned.csv")
    w = csv.writer(f)
    w.writerow(["timestamp_epoch", "ground_truth_mps", "student_mps", "cell", "pa_raw", "pa_corrected"])
    print(f"{dev}  rho {rho:.4f} kg/m3  -> {path}\nFAN OFF: zeroing {a.zero:g} s ...", flush=True)

    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)         # `pkill -f vdas_log` stops it cleanly, as Ctrl+C does
    t0 = time.time()
    last_tx = last_print = 0.0
    zero, offset, n, cells = [], None, 0, set()
    try:
        while True:
            now = time.time()
            if now - last_tx >= 0.6:
                os.write(fd, bytes([0x00, 0x01]))       # keep-alive: report id 0, then 0x01
                last_tx = now
            if not select.select([fd], [], [], 0.2)[0]:
                continue
            r = os.read(fd, 64)
            now = time.time()
            if len(r) < 6 or (r[2] + (256 if r[1] & 0x80 else 0)) != 1 or r[3] != 2:
                continue
            cell = (r[1] >> 3) & 7
            cells.add(cell)
            if cell != a.cell:
                continue
            raw = (r[4] << 8) | r[5]
            if raw in (0x7FFF, 0xFFFF):
                print("cell over/under range", flush=True)
                continue
            pa_raw = -(raw & 0x7FFF) if raw & 0x8000 else raw
            if offset is None:
                zero.append(pa_raw)
                if now - t0 < a.zero:
                    continue
                offset = sum(zero) / len(zero)
                if abs(offset) > 6:
                    print(f"zero {offset:+.2f} Pa: the fan was running. Using +3 Pa; restart with the fan off.")
                    offset = 3.0
                print(f"zero offset {offset:+.2f} Pa from {len(zero)} samples. Recording.", flush=True)
            pa = pa_raw - offset
            v = math.sqrt(2 * abs(pa) / rho)
            n += 1
            w.writerow([f"{now:.6f}", f"{v:.6f}", "", cell, pa_raw, f"{pa:.4f}"])
            if now - last_print >= 1.0:
                f.flush()
                last_print = now
                print(f"{time.strftime('%H:%M:%S')}  {v:6.2f} m/s  dp {pa:+6.1f} Pa  n={n}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        if offset is None:
            print(f"nothing from cell {a.cell}; cells seen: {sorted(cells) or 'none'} (try --cell)")
        try:
            os.write(fd, bytes([0x00, 0x00]))           # tell the box to stop, as the VDAS software does
        except OSError:
            pass
        f.close()
        os.chmod(path, 0o444)                   # finished: read-only, so nothing writes over it
        print(f"\nsaved {n} samples to {path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cell", type=int, default=1, help="AFA5 cell (its instance switch), default 1")
    ap.add_argument("--p", type=float, default=101325.0, help="ambient pressure, Pa")
    ap.add_argument("--t", type=float, default=20.0, help="air temperature, C")
    ap.add_argument("--zero", type=float, default=5.0, help="fan-off zeroing time, s")
    record(ap.parse_args())
