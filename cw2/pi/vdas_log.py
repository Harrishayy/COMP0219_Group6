#!/usr/bin/env python3
"""The tunnel's true speed, read on the Pi: the VDAS box (AFA5 DP cell) plugged into the Pi's USB.

Calibrate with no laptop: everything is on the Pi's clock, so the frames and the truth line up with no lag.

    python3 track_ball.py --record          # terminal 1, fan off
    python3 -u vdas_log.py                  # terminal 2, fan off: zeroes 5 s, then records
    python3 live_compare.py                 # terminal 3: the camera against the tunnel, live
    ... run the demo protocol (both orders), then Ctrl+C both (or pkill -f vdas_log) ...
    python3 vdas_log.py --pair              # pairs the newest VDAS run with the newest frames file, prints the fit

Protocol as the Wind Tunnel Logger's vdas_afa5.py: 64-byte HID reports, device id 1 = AFA5, instance = cell,
2-byte big-endian sign-magnitude Pa; a keep-alive [0, 1] every 0.6 s keeps it streaming. Speed = sqrt(2|dp|/rho)
after the fan-off zero, as the logger does. Needs read/write on /dev/hidraw* (the udev rule in the README).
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


def newest(pattern):
    files = sorted(RUNS.glob(pattern), key=lambda p: p.stat().st_mtime)
    if not files:
        raise SystemExit(f"no {pattern} in {RUNS}")
    return files[-1]


def pair(a):
    """Write <run>_student.csv from a frames file: each frame's sent speed at its Pi time, so the fit's
    arrival delay comes out ~0 (same clock), and print the fit command."""
    run = Path(a.run) if a.run else newest("run_*_aligned.csv")
    frames = Path(a.frames) if a.frames else newest("frames_*.csv")
    student = Path(str(run)[: -len("_aligned.csv")] + "_student.csv")
    if student.exists():
        raise SystemExit(f"{student} already exists: left as it is (it is never overwritten)")
    n = 0
    with open(frames) as src, open(student, "x", newline="") as dst:
        w = csv.writer(dst)
        w.writerow(["timestamp_epoch", "value_mps"])
        for line in src:
            if line[:1].isdigit():
                c = line.strip().split(",")
                if len(c) > 5 and c[5]:
                    w.writerow([c[0], c[5]])
                    n += 1
    print(f"{n} frames -> {student}\nNow fit (from ~/COMP0219_Group6/cw2/pi):\n"
          f"  python3 -m aircam fit {run} --frames {frames}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cell", type=int, default=1, help="AFA5 cell (its instance switch), default 1")
    ap.add_argument("--p", type=float, default=101325.0, help="ambient pressure, Pa")
    ap.add_argument("--t", type=float, default=20.0, help="air temperature, C")
    ap.add_argument("--zero", type=float, default=5.0, help="fan-off zeroing time, s")
    ap.add_argument("--pair", action="store_true", help="pair a VDAS run with a frames file for the fit")
    ap.add_argument("--run", help="with --pair: the run_*_aligned.csv (default newest)")
    ap.add_argument("--frames", help="with --pair: the frames_*.csv (default newest)")
    a = ap.parse_args()
    pair(a) if a.pair else record(a)
