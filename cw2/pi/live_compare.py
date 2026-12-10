#!/usr/bin/env python3
"""Watch the camera against the tunnel while a calibration run is recorded on the Pi: the Wind Tunnel Logger's
view, for the files track_ball.py --record and vdas_log.py write.

    python3 track_ball.py --record      # terminal 1, fan off
    python3 -u vdas_log.py              # terminal 2, fan off (it zeroes for 5 s)
    python3 live_compare.py             # terminal 3: plots both as they are written (about 1 s behind)

Look back at a finished run (on the Pi or the laptop), here 4 times faster than it happened:

    python3 live_compare.py --replay 4 --run RUN_aligned.csv --frames frames_A.csv [frames_B.csv ...]

The window shows, for the last WINDOW seconds:
  - top: the tunnel's speed (VDAS, black) and the camera's (blue, with its uncertainty as a band). Red dots are
    frames where the ball touches the image edge: there the centre, and so the speed, is wrong.
  - bottom: camera minus tunnel at each tunnel sample, paired as the logger pairs them (nearest frame within
    150 ms).
  - right: the numbers. MSE, bias and sigma over the run and over the last 30 s, scored as the demo is (tunnel
    speed 2-10 m/s); each steady hold (tunnel speed still for 3 s) with its camera/tunnel ratio, which is what a
    calibration fit uses; the VDAS zero; the camera's frame rate and how often the ball was lost.

Keys: s saves a picture of the window beside the run, q quits. Both files are only read, never changed.
Needs matplotlib: sudo apt install python3-matplotlib on the Pi.
"""
import argparse
import bisect
import math
import time
from pathlib import Path

import matplotlib.pyplot as plt

RUNS = Path.home() / "track_ball_runs"
FRAME_W, FRAME_H = 1332, 990    # track_ball.py's FRAME_SIZE
WINDOW = 60.0           # seconds shown
PAIR_S = 0.150          # a tunnel sample is paired with the nearest frame within this (the logger's rule)
SCORED = (2.0, 10.0)    # tunnel speeds that are scored
HOLD_S = 3.0            # a hold: the tunnel speed stayed within HOLD_SPREAD for this long
HOLD_SPREAD = 0.3
EDGE_PX = 4             # the ball touches the edge if its circle comes this close to it
REDRAW_S = 0.25


class Tail:
    """New complete lines of a file that may still be growing."""

    def __init__(self, path):
        self.path = Path(path)
        self.file = open(self.path)
        self.rest = ""

    def lines(self):
        self.rest += self.file.read()
        *done, self.rest = self.rest.split("\n")
        return done


class Frames:
    """The camera's rows from track_ball.py --record: time, speed, uncertainty, ball centre and radius."""

    def __init__(self, paths):
        self.tails = [Tail(p) for p in paths]
        self.t, self.v, self.sigma, self.x, self.y, self.r = [], [], [], [], [], []
        self.settings = ""

    def read(self):
        rows = []
        for tail in self.tails:
            for line in tail.lines():
                if line.startswith("# track_ball"):
                    self.settings = line[2:]
                elif line[:1].isdigit():
                    c = line.split(",")
                    lost = c[1] == ""
                    rows.append((float(c[0]), float(c[5]), float(c[6]),
                                 math.nan if lost else float(c[1]), math.nan if lost else float(c[2]),
                                 math.nan if lost else float(c[3])))
        for row in sorted(rows):        # several files (replay): keep the frames in time order
            for column, value in zip((self.t, self.v, self.sigma, self.x, self.y, self.r), row):
                column.append(value)


class Tunnel:
    """The VDAS rows from vdas_log.py: time, true speed, and the zero offset that was taken off."""

    def __init__(self, path):
        self.tail = Tail(path)
        self.t, self.v, self.zero = [], [], math.nan

    def read(self):
        for line in self.tail.lines():
            c = line.split(",")
            if line[:1].isdigit() and len(c) >= 6:
                self.t.append(float(c[0]))
                self.v.append(float(c[1]))
                self.zero = float(c[4]) - float(c[5])


def at_edge(x, y, r):
    return x - r < EDGE_PX or y - r < EDGE_PX or x + r > FRAME_W - EDGE_PX or y + r > FRAME_H - EDGE_PX


def nearest_frame(frames, t, upto):
    """Index of the frame nearest t, among the first `upto`, if within PAIR_S; else None."""
    i = bisect.bisect_left(frames.t, t, 0, upto)
    best = min((j for j in (i - 1, i) if 0 <= j < upto), key=lambda j: abs(frames.t[j] - t), default=None)
    return best if best is not None and abs(frames.t[best] - t) <= PAIR_S else None


def stats(errors):
    if not errors:
        return "   n 0"
    n = len(errors)
    bias = sum(errors) / n
    mse = sum(e * e for e in errors) / n
    return f"   n {n:4d}  MSE {mse:5.2f}  bias {bias:+5.2f}  sigma {math.sqrt(max(mse - bias * bias, 0)):4.2f}"


def newest(pattern, since):
    files = [p for p in RUNS.glob(pattern) if p.stat().st_mtime >= since]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", help="the VDAS file, run_*_aligned.csv (default: the one vdas_log.py is writing)")
    ap.add_argument("--frames", nargs="+", help="the frames file(s) (default: the one track_ball.py is writing)")
    ap.add_argument("--replay", type=float, default=0, metavar="SPEED",
                    help="play finished files back at SPEED times real time, instead of following them live")
    ap.add_argument("--window", type=float, default=WINDOW, help="seconds shown (default %(default)g)")
    a = ap.parse_args()

    start = time.time()
    if a.replay:
        if not (a.run and a.frames):
            raise SystemExit("--replay needs --run and --frames")
        run, frame_files = Path(a.run), [Path(f) for f in a.frames]
    else:   # files written from a minute before this started: the run in progress, not an old one
        print("Waiting for track_ball.py --record and vdas_log.py to start writing ...")
        while True:
            run = Path(a.run) if a.run else newest("run_*_aligned.csv", start - 60)
            frame = Path(a.frames[0]) if a.frames else newest("frames_*.csv", start - 60)
            if run and frame:
                frame_files = [Path(f) for f in a.frames] if a.frames else [frame]
                break
            time.sleep(0.5)
    print(f"tunnel: {run}\ncamera: {', '.join(map(str, frame_files))}")
    frames, tunnel = Frames(frame_files), Tunnel(run)

    plt.rcParams["keymap.save"] = []        # s is ours: save a picture
    plt.rcParams["keymap.quit"] = ["q"]
    fig = plt.figure(figsize=(13, 7))
    fig.canvas.manager.set_window_title(f"live_compare: {run.name}")
    grid = fig.add_gridspec(4, 3)
    top = fig.add_subplot(grid[:3, :2])
    bottom = fig.add_subplot(grid[3, :2], sharex=top)
    side = fig.add_subplot(grid[:, 2])
    side.axis("off")
    (truth_line,) = top.plot([], [], "k-", lw=2, label="tunnel (VDAS)")
    (camera_line,) = top.plot([], [], "-", color="tab:blue", lw=0.8, label="camera")
    (edge_dots,) = top.plot([], [], ".", color="red", ms=3, label="ball at image edge")
    band = [None]
    top.axhspan(*SCORED, color="0.95", zorder=0)
    top.set_ylabel("speed (m/s)")
    top.legend(loc="upper left")
    top.grid(alpha=0.3)
    (error_dots,) = bottom.plot([], [], ".", color="tab:blue", ms=4)
    bottom.axhline(0, color="k", lw=0.8)
    bottom.set_ylabel("camera - tunnel")
    bottom.set_xlabel("seconds since the run started")
    bottom.grid(alpha=0.3)
    warning = side.text(0, 1, "", va="top", family="monospace", fontsize=10, color="red", weight="bold",
                        transform=side.transAxes)
    panel = side.text(0, 0.9, "", va="top", family="monospace", fontsize=9, transform=side.transAxes)

    paired_t, errors, scored, holds = [], [], [], []
    hold = None           # the hold in progress: [first tunnel index, last tunnel index]
    done = 0              # tunnel samples already paired
    wall0, t0 = time.time(), None

    def save(event):
        if event.key == "s":
            path = run.with_name(run.name.replace("_aligned.csv", "") + time.strftime("_compare_%H%M%S.png"))
            fig.savefig(path, dpi=110)
            print(f"saved {path}")
    fig.canvas.mpl_connect("key_press_event", save)

    while plt.fignum_exists(fig.number):
        frames.read()
        tunnel.read()
        if t0 is None and frames.t and tunnel.t:
            t0 = min(frames.t[0], tunnel.t[0])
        if t0 is None:
            plt.pause(REDRAW_S)
            continue
        now = t0 + (time.time() - wall0) * a.replay if a.replay else time.time()
        nf = bisect.bisect_right(frames.t, now)         # what is visible at `now` (all of it when live)
        nt = bisect.bisect_right(tunnel.t, now)

        # Pair each tunnel sample with its frame, once frames past it have arrived
        while done < nt and nf and frames.t[nf - 1] > tunnel.t[done] + PAIR_S:
            j = nearest_frame(frames, tunnel.t[done], nf)
            if j is not None:
                e = frames.v[j] - tunnel.v[done]
                paired_t.append(tunnel.t[done])
                errors.append(e)
                if SCORED[0] <= tunnel.v[done] <= SCORED[1]:
                    scored.append((tunnel.t[done], e))
            # holds: the tunnel speed steady for HOLD_S
            if hold and abs(tunnel.v[done] - tunnel.v[hold[0]]) <= HOLD_SPREAD:
                hold[1] = done
            else:
                if hold and tunnel.t[hold[1]] - tunnel.t[hold[0]] >= HOLD_S and tunnel.v[hold[0]] > 1.0:
                    holds.append(hold)
                hold = [done, done]
            done += 1

        # Plot the last WINDOW seconds
        lo = now - a.window
        f0, g0 = bisect.bisect_left(frames.t, lo, 0, nf), bisect.bisect_left(tunnel.t, lo, 0, nt)
        step = 3                                        # every 3rd frame (40 a second) is plenty to draw
        ft = [t - t0 for t in frames.t[f0:nf:step]]
        fv, fs = frames.v[f0:nf:step], frames.sigma[f0:nf:step]
        camera_line.set_data(ft, fv)
        if band[0]:
            band[0].remove()
        band[0] = top.fill_between(ft, [v - s for v, s in zip(fv, fs)], [v + s for v, s in zip(fv, fs)],
                                   color="tab:blue", alpha=0.2, lw=0)
        edge = [(frames.t[i] - t0, frames.v[i]) for i in range(f0, nf, step)
                if not math.isnan(frames.x[i]) and at_edge(frames.x[i], frames.y[i], frames.r[i])]
        edge_dots.set_data([p[0] for p in edge], [p[1] for p in edge])
        truth_line.set_data([t - t0 for t in tunnel.t[g0:nt]], tunnel.v[g0:nt])
        p0 = bisect.bisect_left(paired_t, lo)
        error_dots.set_data([t - t0 for t in paired_t[p0:]], errors[p0:])
        top.set_xlim(max(lo - t0, 0), max(now - t0, a.window))
        top.set_ylim(0, max([12.0] + fv + tunnel.v[g0:nt]) * 1.05)
        recent = errors[p0:] or [0.0]
        span = max(1.0, max(abs(e) for e in recent) * 1.1)
        bottom.set_ylim(-span, span)

        # The numbers
        last_s = 1.0              # the last second of frames (the file arrives in one-second gulps)
        f1 = bisect.bisect_left(frames.t, frames.t[nf - 1] - last_s, 0, nf) if nf else 0
        seen = frames.x[f1:nf]
        lost = sum(math.isnan(x) for x in seen)
        touching = sum(1 for i in range(f1, nf) if not math.isnan(frames.x[i])
                       and at_edge(frames.x[i], frames.y[i], frames.r[i]))
        fps = (nf - f1) / last_s
        cam_now = frames.v[nf - 1] if nf else math.nan
        vdas_now = tunnel.v[nt - 1] if nt else math.nan
        lines = [
            time.strftime("%H:%M:%S", time.localtime(now)) + ("   REPLAY x%g" % a.replay if a.replay else "   LIVE"),
            "",
            f"tunnel {vdas_now:6.2f} m/s",
            f"camera {cam_now:6.2f} m/s   diff {cam_now - vdas_now:+.2f}",
            "",
            "scored (tunnel 2-10 m/s), as the logger pairs:",
            " whole run" + stats([e for _, e in scored]),
            " last 30 s" + stats([e for t, e in scored if t > now - 30]),
            "",
            f"VDAS zero {tunnel.zero:+.2f} Pa   camera {fps:3.0f} fps",
            f"last 1 s: ball lost {100 * lost / max(len(seen), 1):3.0f} %, at edge {100 * touching / max(len(seen), 1):3.0f} %",
            "",
            "holds (tunnel steady >= 3 s):",
            "  time      tunnel  camera  ratio",
        ]
        for h0, h1 in holds[-12:]:
            g = tunnel.v[h0:h1 + 1]
            ts, te = tunnel.t[h0], tunnel.t[h1]
            c = [frames.v[i] for i in range(bisect.bisect_left(frames.t, ts), bisect.bisect_right(frames.t, te))]
            if c:
                tv, cv = sum(g) / len(g), sorted(c)[len(c) // 2]
                lines.append(f"  {time.strftime('%H:%M:%S', time.localtime(ts))}  {tv:6.2f}  {cv:6.2f}  {cv / tv:5.2f}")
        keep = ("K=", "ARM_MM=", "mm_per_px=")
        sent = [w.split("=") for w in frames.settings.split() if w.startswith(keep)]
        lines += ["", "tracker sent: " + "  ".join(f"{k} {float(v):.3g}" for k, v in sent)]
        panel.set_text("\n".join(lines))
        alerts = []
        if touching:
            alerts.append("BALL AT IMAGE EDGE: speed wrong")
        if seen and lost / len(seen) > 0.2:
            alerts.append("BALL LOST in many frames")
        if not a.replay and frames.t and now - frames.t[-1] > 2.5:
            alerts.append("no frames for 2 s: is track_ball running?")
        if not a.replay and tunnel.t and now - tunnel.t[-1] > 2.5:
            alerts.append("no VDAS for 2 s: is vdas_log running?")
        warning.set_text("\n".join(alerts))
        top.set_title(f"camera vs tunnel   {run.name}")
        if a.replay and nf == len(frames.t) and nt == len(tunnel.t) and now > max(frames.t[-1], tunnel.t[-1]):
            print("end of the recording:\n whole run" + stats([e for _, e in scored]))
            while plt.fignum_exists(fig.number):
                plt.pause(0.5)
            break
        plt.pause(REDRAW_S)

    print("scored (tunnel 2-10 m/s):" + stats([e for _, e in scored]))


if __name__ == "__main__":
    main()
