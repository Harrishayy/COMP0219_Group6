"""Make every data figure and every result number of the Coursework 2 report from the recorded files.

    .venv/bin/python analysis/make_figures.py        (from cw2/; needs NumPy, SciPy, OpenCV and Matplotlib)

Writes figures/*.pdf (for the report), figures/*.png (to look at) and results/metrics.tex (the \\R{...} numbers).
"""
import csv
import re
import sys
from pathlib import Path

import cv2
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Arc, Circle, FancyArrowPatch, FancyBboxPatch, Polygon, Rectangle
from scipy.optimize import least_squares, minimize
from scipy.signal import find_peaks

HERE = Path(__file__).resolve().parent
CW2 = HERE.parent
sys.path.insert(0, str(CW2 / "pi"))
import tap_test                                                                    # noqa: E402
import track_ball as tb                                                            # noqa: E402
from aircam import fit                                                             # noqa: E402

DEMO = CW2 / "data/Group6"                     # the two assessed runs of 17 Dec
RUNS = CW2 / "data/calibration_runs"           # the calibration runs of 10, 11 and 16 Dec and the 17 Dec rehearsal
VIDEO = RUNS / "video_20261210_111428.mp4"
(HERE / "figures").mkdir(exist_ok=True)
(HERE / "results").mkdir(exist_ok=True)
LOW, HIGH = 2.0, 10.0
K_FINAL, K_CAD, ARM, BETA, CAL_REL = 9.0, 9.11, 114.0, 0.42, 0.05

REF, SENSOR, SECOND, GREY, INK = "#257de0", "#f47230", "#6a4ce2", "#8c8c8c", "#191919"
COL, WIDE = 3.45, 7.1                          # IEEE column and page width, inches
plt.rcParams.update({"font.family": "STIXGeneral", "mathtext.fontset": "stix", "font.size": 8, "axes.titlesize": 8,
                     "axes.labelsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 7,
                     "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": 0.6,
                     "xtick.major.width": 0.6, "ytick.major.width": 0.6, "lines.linewidth": 1.1,
                     "pdf.fonttype": 42, "axes.axisbelow": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.5})
metrics = {}


# ---------------------------------------------------------------- the law, forwards and backwards
tb.ARM_MM, tb.BETA, tb.CD_FROM_RE, tb.CORR = ARM, BETA, True, None
GRID = np.arange(0, 146.5, 0.05)
_curves = {}


def curve(k):
    if k not in _curves:
        tb.K = k
        _curves[k] = np.array([tb.speed_from_shift(x) for x in GRID])
    return _curves[k]


def speed(shift, k=K_FINAL):
    return np.interp(np.clip(shift, 0, None), GRID, curve(k))


def shift_of(v, k=K_FINAL):
    return np.interp(v, curve(k), GRID)


def in_band(ref):
    return (ref >= LOW) & (ref <= HIGH)


def score(ref, est):
    e = (est - ref)[in_band(ref)]
    return {"mse": np.mean(e ** 2), "rmse": np.sqrt(np.mean(e ** 2)), "bias": e.mean(), "sd": e.std(), "n": e.size}


def aligned(path):
    with open(path, newline="") as f:
        rows = [[float(r[c] or "nan") for c in ("timestamp_epoch", "ground_truth_mps", "student_mps")]
                for r in csv.DictReader(f)]
    a = np.array(rows).T
    a = a[:, np.isfinite(a).all(0)]
    return a[0] - a[0, 0], a[1], a[2]


# ---------------------------------------------------------------- every run: time, reference, ball shift
def from_stream(path, k_sent, scale=1.0, drop=None):
    """The shift behind each streamed speed. `scale` turns a run sent with a fixed mm/px into the ball-width scale."""
    t, ref, sent = aligned(path)
    keep = np.ones(t.size, bool) if drop is None else ~((t > drop[0]) & (t < drop[1]))
    return t[keep], ref[keep], (shift_of(sent, k_sent) * scale)[keep]


def from_frames(stem, frames, rest=None):
    run, q = fit.load_run(RUNS / f"{stem}_aligned.csv"), fit.load_frames(RUNS / frames)
    m = q["meta"]
    rx, ry = rest or (m["rest_x"], m["rest_y"])
    delay = fit.arrival_delay(run["t_st"], run["v_st"], q["t"], q["v"])["delay"]
    d = np.hypot(q["x"] - rx, q["y"] - ry) * tb.BALL_MM / m["ball_px"]
    last = np.maximum.accumulate(np.where(np.isfinite(d), np.arange(d.size), 0))
    d, tf = np.nan_to_num(d[last]), q["t"] + delay
    ok = (run["t_gt"] >= tf[0]) & (run["t_gt"] <= tf[-1])
    tg = run["t_gt"][ok]
    return tg - tg[0], run["v_gt"][ok], d[np.clip(np.searchsorted(tf, tg, side="right") - 1, 0, d.size - 1)]


rest_r1 = fit.load_frames(RUNS / "frames_20261210_111428.csv")["meta"]
rest_r1 = (rest_r1["rest_x"], rest_r1["rest_y"])
runs = {  # 16 Dec: ball widths 146.8 and 147.6 px are from the set-up notes of that day
    "10Dec1": from_frames("run_20261210_111425", "frames_20261210_111428.csv"),
    "10Dec2": from_frames("run_20261210_111634", "frames_20261210_111637.csv", rest_r1),
    "11Dec": from_stream(RUNS / "run_20261211_125355_aligned.csv", 9.11),
    "16Dec1": from_stream(RUNS / "team4_20261216_163356_aligned.csv", 9.42, 40 / 146.8 / 0.298),
    "16Dec2": from_stream(RUNS / "team4_20261216_163514_aligned.csv", 9.42, 40 / 146.8 / 0.298),
    "16Dec3": from_stream(RUNS / "team4_20261216_170917_aligned.csv", 8.17, 40 / 147.6 / 0.298, (61.5, 70)),
}
EARLIER = list(runs)
runs["17Dec"] = from_stream(RUNS / "team6_20261217_100023_aligned.csv", K_FINAL)
DEMO_FILES = {"Demo1": DEMO / "Group6_log1_20261217_114458_aligned.csv",
              "Demo2": DEMO / "Group6_log2_20261217_114843_aligned.csv"}
for name, path in DEMO_FILES.items():
    runs[name] = from_stream(path, K_FINAL)

for name, (t, ref, d) in runs.items():
    s = score(ref, speed(d))
    for key, fmt in (("mse", ".2f"), ("rmse", ".2f"), ("bias", "+.2f"), ("sd", ".2f"), ("n", "d")):
        metrics[name + key] = format(s[key], fmt)
for name, path in DEMO_FILES.items():                       # the scores of what was sent, to three decimals
    _, ref, sent = aligned(path)
    s = score(ref, sent)
    metrics[name + "msefull"], metrics[name + "rmsefull"] = f"{s['mse']:.3f}", f"{s['rmse']:.3f}"
    metrics[name + "biasshare"] = f"{100 * s['bias'] ** 2 / s['mse']:.0f}"
metrics["EarlierMean"] = f"{np.mean([score(r, speed(d))['mse'] for r, d in ((runs[n][1], runs[n][2]) for n in EARLIER)]):.2f}"

# leave-one-run-out: choose K on five runs, score the sixth
ks = np.round(np.arange(8.0, 10.01, 0.02), 2)
table = np.array([[score(runs[n][1], speed(runs[n][2], k))["mse"] for n in EARLIER] for k in ks])
metrics["SharedK"] = f"{ks[table.mean(1).argmin()]:.2f}"
own = [ks[table[:, j].argmin()] for j in range(len(EARLIER))]
k_sd = np.std(own, ddof=1) / np.mean(own)                   # how far one run's best gain is from the shared one
metrics["OwnKsd"] = f"{100 * k_sd:.1f}"
metrics["OwnKmin"], metrics["OwnKmax"] = f"{min(own):.1f}", f"{max(own):.1f}"
metrics["LOO"] = f"{np.mean([table[np.delete(table, j, 1).mean(1).argmin(), j] for j in range(len(EARLIER))]):.2f}"
def curve_mse(names, k, c):
    """Mean MSE of these runs with the law at gain k and the correction curve c = (g, a, b) on top (track_ball.correct)."""
    return np.mean([score(runs[n][1], tb.correct(speed(runs[n][2], k), tuple(c)))["mse"] for n in names])


curve_loo = []                                              # the curve under the same test: fitted on five runs, scored on the sixth
for j, held in enumerate(EARLIER):
    train = EARLIER[:j] + EARLIER[j + 1:]
    k = ks[np.delete(table, j, 1).mean(1).argmin()]
    c = minimize(lambda c: curve_mse(train, k, c), [1.0, 0.0, 0.0], method="Nelder-Mead",
                 options={"xatol": 1e-5, "fatol": 1e-6, "maxiter": 2000}).x
    curve_loo.append(curve_mse([held], k, c))
metrics["CurveLOO"] = f"{np.mean(curve_loo):.2f}"
relative = [(speed(d) - r)[(r > 4) & (r <= HIGH)] / r[(r > 4) & (r <= HIGH)] for _, r, d in (runs[n] for n in EARLIER)]
metrics["PriorRel"] = f"{100 * np.sqrt(np.mean([np.mean(x ** 2) for x in relative])):.0f}"
past = EARLIER[:3]                                          # K from 10 and 11 Dec only, scored on 16 Dec
j = [EARLIER.index(n) for n in past]
k_past = ks[table[:, j].mean(1).argmin()]
metrics["PastK"] = f"{k_past:.1f}"
for n, stem in (("16Dec1", "163356"), ("16Dec2", "163514")):
    metrics[n + "past"] = f"{score(runs[n][1], speed(runs[n][2], k_past))['mse']:.2f}"
    _, ref, sent = aligned(RUNS / f"team4_20261216_{stem}_aligned.csv")
    metrics[n + "fixed"] = f"{score(ref, sent)['mse']:.2f}"
for name in ("Demo1", "Demo2"):                             # hindsight: the gain or the zero that fits each run best
    _, ref, d = runs[name]
    fits = [(score(ref, speed(d, k))["mse"], k) for k in np.round(np.arange(7.6, 10, 0.05), 2)]
    metrics[name + "ownK"], metrics[name + "ownKmse"] = f"{min(fits)[1]:.2f}", f"{min(fits)[0]:.2f}"
    fits = [(score(ref, speed(d + o))["mse"], o) for o in np.arange(-12, 6, 0.25)]
    metrics[name + "zero"], metrics[name + "zeromse"] = f"{-min(fits)[1]:.1f}", f"{min(fits)[0]:.2f}"


ks_demo = np.round(np.arange(7.6, 10.0, 0.05), 2)           # hindsight: the one gain that suits both assessed runs
both = [np.mean([score(runs[n][1], speed(runs[n][2], k))["mse"] for n in ("Demo1", "Demo2")]) for k in ks_demo]
k_demo = ks_demo[int(np.argmin(both))]
metrics["DemoK"], metrics["DemoKdrop"] = f"{k_demo:.2f}", f"{100 * (1 - k_demo / K_FINAL):.0f}"
for name in ("Demo1", "Demo2"):
    metrics[name + "Kmse"] = f"{score(runs[name][1], speed(runs[name][2], k_demo))['mse']:.2f}"


# ---------------------------------------------------------------- the Pi's own recording of the demo
def demo_recording():
    """The zeros of the Pi's demo recording: [(header values, rows of time, x, y)], one entry per zero."""
    parts = []
    for line in open(DEMO / "pi/frames_20261217_114329.csv"):
        if "track_ball K" in line:
            parts.append(({k: float(v) for k, v in re.findall(r"(\w+)=([\d.]+)", line)}, []))
        elif line[0].isdigit():
            parts[-1][1].append([float(c) if c else np.nan for c in line.split(",")[:3]])
    return [(head, np.array(rows)) for head, rows in parts]


zeros = demo_recording()[-2:]                               # the zero of run 1 and the zero of run 2
gaps = [np.diff(rows[:, 0]).max() for _, rows in zeros]
metrics["DemoDistLow"], metrics["DemoDistHigh"] = (f"{x:.0f}" for x in sorted(1974 * h["mm_per_px"] for h, _ in zeros))
metrics["DemoFound"] = f"{100 * np.mean(np.concatenate([np.isfinite(rows[:, 1]) for _, rows in zeros])):.2f}"
metrics["DemoFrameGap"] = f"{1000 * max(gaps):.1f}"
status = re.findall(r"([\d.]+) ms each", open(DEMO / "pi/session_20261217_114326_tracker.log").read())
metrics["DemoMs"] = f"{np.median([float(x) for x in status]):.1f}"

# the ball was swung by hand between the runs: the centre of that swing is its true rest, whatever the friction
head, rows = zeros[0]
xy_mm = (rows[:, 1:] - [head["rest_x"], head["rest_y"]]) * head["mm_per_px"]
ok = np.isfinite(xy_mm[:, 0])
hinge = least_squares(lambda c: np.hypot(*(xy_mm[ok] - c[:2]).T) - c[2], [0, -120, 120]).x
angle = np.arctan2(xy_mm[:, 0] - hinge[0], xy_mm[:, 1] - hinge[1])
swing = ok & (rows[:, 0] > 1797508037) & (rows[:, 0] < 1797508047)      # 11:47:17 to 11:47:27
a = angle[swing]
turns = np.sort(np.r_[find_peaks(a, prominence=0.014, distance=15)[0], find_peaks(-a, prominence=0.014, distance=15)[0]])
centres = [(a[i] + 2 * a[j] + a[k]) / 4 for i, j, k in zip(turns, turns[1:], turns[2:])]
offsets = hinge[2] * (np.array(centres) - np.arctan2(-hinge[0], -hinge[1]))
pairs = (offsets[1:-1:2] + offsets[2::2]) / 2               # the decay biases neighbours in opposite directions
true_rest = [pairs.mean(), pairs.mean() - (zeros[1][0]["rest_x"] - head["rest_x"]) * head["mm_per_px"]]
print("true rest beyond the zero, mm:", np.round(offsets, 1), "-> run 1, run 2:", np.round(true_rest, 1))
metrics["SwingRest"] = f"{true_rest[0]:.0f}"
metrics["ZeroMove"] = f"{abs(zeros[1][0]['rest_x'] - head['rest_x']) * head['mm_per_px']:.1f}"     # run 2's zero against run 1's
for name, off in zip(("Demo1", "Demo2"), true_rest):
    _, ref, d = runs[name]
    metrics[name + "swingmse"] = f"{score(ref, speed(np.maximum(d - off, 0)))['mse']:.2f}"


def steady(t, ref, est, least=3.0):
    """Mean reference and mean error on each stretch where the reference holds still for `least` seconds."""
    still = np.array([np.ptp(ref[(t >= x - 1) & (t <= x + 1)]) < 0.75 for x in t]) & in_band(ref)
    out, i = [], 0
    while i < t.size:
        j = i
        while j < t.size and still[j] and abs(ref[j] - ref[i]) < 0.75:
            j += 1
        if j > i and t[j - 1] - t[i] >= least:
            out.append((ref[i:j].mean(), est[i:j].mean(), est[i:j].std()))
        i = max(j, i + 1)
    return np.array(out).reshape(-1, 3)


# ---------------------------------------------------------------- arm length from the ball's path
arms = []
for name in ("frames_20261210_111428.csv", "frames_20261210_111637.csv"):
    _, xy, meta = tap_test.load(str(RUNS / name))
    _, _, radius = tap_test.fit_circle(tap_test.undistort(xy))
    arms.append(radius * tb.BALL_MM / meta["ball_px"])
metrics["ArmLow"], metrics["ArmHigh"] = f"{min(arms):.0f}", f"{max(arms):.0f}"

_, xy, meta = tap_test.load(str(RUNS / "frames_20261210_111428.csv"))
rest = np.array([[meta["rest_x"], meta["rest_y"]]])
raw = np.hypot(*(xy - rest).T)
und = np.hypot(*(tap_test.undistort(xy) - tap_test.undistort(rest)).T)
far = raw > np.percentile(raw, 90)
metrics["DistortPct"] = f"{100 * abs(np.median(und[far] / raw[far]) - 1):.1f}"


# ---------------------------------------------------------------- uncertainty, timing and stream of the demo runs
cover = {}
for name, path in DEMO_FILES.items():
    a = np.genfromtxt(path, delimiter=",", skip_header=1, usecols=(1, 2, 3, 4)).T
    st = np.genfromtxt(str(path).replace("aligned", "student"), delimiter=",", skip_header=1, usecols=(1, 5)).T
    t, ref, est, u = a
    m = in_band(ref)
    e, scatter2 = np.abs(est - ref)[m], np.clip(u ** 2 - (CAL_REL * est) ** 2, 0, None)[m]
    for rel in (CAL_REL, 0.08):
        sig = np.sqrt(scatter2 + (rel * est[m]) ** 2)
        cover[name, rel] = [100 * np.mean(e <= sig), 100 * np.mean(e <= 2 * sig)]
        tag = {CAL_REL: "five", 0.08: "eight"}[rel]
        metrics[f"{name}cov1{tag}"], metrics[f"{name}cov2{tag}"] = (f"{x:.0f}" for x in cover[name, rel])
    delays = np.arange(0, 1.001, 0.02)
    late = [np.mean((np.interp(t - x, st[0], st[1]) - ref)[m] ** 2) for x in delays]
    metrics[name + "lag"], metrics[name + "lagmse"] = f"{delays[np.argmin(late)]:.2f}", f"{min(late):.2f}"
    span = st[0, -1] - st[0, 0]
    metrics[name + "lines"], metrics[name + "span"] = f"{st.shape[1]:,}".replace(",", "\\,"), f"{span:.1f}"
    metrics[name + "rate"] = f"{(st.shape[1] - 1) / span:.1f}"
    metrics[name + "gap"] = f"{1000 * np.diff(st[0]).max():.0f}"
    ts, shift = st[0] - st[0, 0], shift_of(st[1])
    metrics[name + "restbefore"] = f"{shift[ts < 3].mean():.1f}"
    metrics[name + "restafter"] = f"{shift[ts > ts[-1] - 2].mean():.1f}"
    metrics[name + "endspeed"] = f"{st[1][ts > ts[-1] - 2].mean():.1f}"
    total = np.sum((est - ref)[m] ** 2)
    for label, lo, hi in (("A", 2, 4), ("B", 4, 6), ("C", 6, 8), ("D", 8, 10.001)):
        k = m & (ref >= lo) & (ref < hi)
        metrics[f"{name}share{label}"] = f"{100 * np.sum((est - ref)[k] ** 2) / total:.0f}"
        metrics[f"{name}bias{label}"] = f"{(est - ref)[k].mean():+.2f}"
        metrics[f"{name}rmse{label}"] = f"{np.sqrt(np.mean((est - ref)[k] ** 2)):.2f}"
plateaus = {n: steady(t, r, speed(d)) for n, (t, r, d) in runs.items()}
points = np.concatenate(list(plateaus.values()))
lv1, lv2 = plateaus["Demo1"], plateaus["Demo2"]           # the same sequence of levels in both runs, in order
lower = [(a[1] - a[0]) - (b[1] - b[0]) for a, b in zip(lv1, lv2) if abs(a[0] - b[0]) < 0.3]
metrics["LevelLow"], metrics["LevelHigh"] = f"{min(lower):.2f}", f"{max(lower):.2f}"
for name, lv in (("Demo1", lv1), ("Demo2", lv2)):
    top = lv[np.argmax(lv[:, 0])]
    metrics[name + "top"], metrics[name + "toperr"] = f"{top[0]:.1f}", f"{top[1] - top[0]:+.2f}"
t2, r2, e2 = aligned(DEMO_FILES["Demo2"])
tail = in_band(r2) & (t2 > t2[r2 > 3][-1])                  # the scored low hold after the last ramp down of run 2
metrics["Demo2tailn"] = f"{tail.sum()}"
metrics["Demo2notail"] = f"{np.mean((e2 - r2)[in_band(r2) & ~tail] ** 2):.2f}"
metrics["SteadyCount"] = f"{len(points)}"
metrics["WithinEight"] = f"{np.sum(np.abs(points[:, 1] / points[:, 0] - 1) <= 0.08)}"
scatter = np.concatenate([plateaus["Demo1"], plateaus["Demo2"]])[:, 2]
metrics["SteadySD"] = f"{np.median(scatter):.2f}"
for v in (2, 4, 6, 8, 10):                                  # the error budget, in m/s at each speed
    part = {"zero": (speed(shift_of(v) + 3.5) - speed(shift_of(v) - 3.5)) / 2,      # half the 7 mm seen after wind
            "gain": k_sd * v, "scale": speed(1.02 * shift_of(v)) - v, "noise": np.median(scatter),
            "ref": 1 / (1.204 * v) / np.sqrt(12)}                                   # the reference's 1 Pa steps
    part["total"] = np.sqrt(sum(x ** 2 for x in part.values()))
    for key, x in part.items():
        metrics[f"{key}{v}"] = f"{x:.2f}"
    metrics[f"shift{v}"] = f"{shift_of(v):.0f}"
    metrics[f"angle{v}"] = f"{2 * np.degrees(np.arcsin(shift_of(v) / (2 * ARM))):.0f}"


# ---------------------------------------------------------------- does the arm length matter? the same fit with the longer arm
def arm_test(arm):
    """Refit K for this arm on the six calibration runs: the gain, its leave-one-out MSE, and the demo runs' MSE."""
    tb.ARM_MM = arm
    laws = {}
    for k in np.round(np.arange(8.0, 12.01, 0.05), 2):
        tb.K = k
        laws[k] = np.array([tb.speed_from_shift(x) for x in GRID])
    tb.ARM_MM = ARM

    def mse(n, k):
        return score(runs[n][1], np.interp(runs[n][2], GRID, laws[k]))["mse"]
    gains = np.array(list(laws))
    grid = np.array([[mse(n, k) for n in EARLIER] for k in gains])
    best = gains[grid.mean(1).argmin()]
    loo = np.mean([grid[np.delete(grid, j, 1).mean(1).argmin(), j] for j in range(len(EARLIER))])
    return best, loo, mse("Demo1", best), mse("Demo2", best)


for tag, arm in (("Cad", ARM), ("Path", np.mean(arms))):
    best, loo, one, two = arm_test(arm)
    metrics[f"Arm{tag}"], metrics[f"Arm{tag}K"], metrics[f"Arm{tag}LOO"] = f"{arm:.0f}", f"{best:.1f}", f"{loo:.2f}"
    metrics[f"Arm{tag}one"], metrics[f"Arm{tag}two"] = f"{one:.2f}", f"{two:.2f}"
change = [loo - float(metrics["LOO"]), one - float(metrics["Demo1msefull"]), two - float(metrics["Demo2msefull"])]
metrics["ArmChange"] = f"{max(abs(x) for x in change):.2f}"                         # the largest change in MSE, either way
print("MSE change with the longer arm (left-out runs, demo 1, demo 2):", np.round(change, 3))


def save(fig, name):
    fig.savefig(HERE / f"figures/{name}.pdf")
    fig.savefig(HERE / f"figures/{name}.png", dpi=220)
    plt.close(fig)


# ---------------------------------------------------------------- Fig. 2: signal chain
def block_diagram():
    fig, ax = plt.subplots(figsize=(COL, 2.75))
    fig.subplots_adjust(0, 0, 1, 1)
    ax.set(xlim=(0, 100), ylim=(0, 80))
    ax.axis("off")

    def box(x, y, w, h, title, text, face="#ffffff", edge="#555555"):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.5", fc=face, ec=edge, lw=0.8))
        ax.text(x + w / 2, y + h - 3.4, title, ha="center", va="center", fontsize=7.6, fontweight="bold")
        ax.text(x + w / 2, y + (h - 5) / 2, text, ha="center", va="center", fontsize=6.8, linespacing=1.15)

    def arrow(a, b, label="", dx=0, dy=0):
        ax.add_patch(FancyArrowPatch(a, b, arrowstyle="-|>", mutation_scale=7, lw=0.9, color="#333333",
                                     shrinkA=0, shrinkB=0))
        if label:
            ax.text((a[0] + b[0]) / 2 + dx, (a[1] + b[1]) / 2 + dy, label, fontsize=6.4, ha="center", va="center",
                    color="#333333")

    box(2, 61, 42, 17, "Passive pendulum", "40 mm orange ball\nno power, no wires", "#fdeee5", SENSOR)
    box(57, 61, 41, 17, "HQ camera, 6 mm lens", "1332 × 990 at 120 fps\nside view of the swing")
    arrow((44, 69.5), (57, 69.5), "light", dy=2.4)
    ax.add_patch(FancyBboxPatch((1, 18.5), 98, 38, boxstyle="round,pad=0,rounding_size=1.5", fc="#f5f8fd", ec=REF,
                                lw=0.8, ls="--"))
    ax.text(3, 53.3, "Raspberry Pi 5", fontsize=7.6, color=REF, fontweight="bold", va="center")
    box(68, 37, 29, 13, "1  Find ball", "colour mask, centroid")
    box(35.5, 37, 29, 13, "2  Shift $d$", "px to mm by ball width")
    box(3, 37, 29, 13, "3  Angle $\\theta$", "chord to angle")
    box(3, 20.5, 29, 13, "4  Airspeed $\\hat v$", "pendulum law")
    box(35.5, 20.5, 29, 13, "5  Uncertainty $u$", "scatter and calibration")
    box(68, 20.5, 29, 13, "6  Output", "hold, 200 lines/s")
    arrow((82.5, 61), (82.5, 50), "120 fps", dx=7.5, dy=-2.6)
    arrow((68, 43.5), (64.5, 43.5))
    arrow((35.5, 43.5), (32, 43.5))
    arrow((17.5, 37), (17.5, 33.5))
    arrow((32, 27), (35.5, 27))
    arrow((64.5, 27), (68, 27))
    box(57, 1, 41, 11.5, "Wind Tunnel Logger", "laptop, records only", "#f3f3f3")
    box(2, 1, 42, 11.5, "Pitot reference", "VDAS, 4 readings/s", "#f3f3f3")
    arrow((82.5, 20.5), (82.5, 12.5), "UART to USB, 115200 baud", dx=-19, dy=-0.9)
    arrow((44, 6.7), (57, 6.7))
    save(fig, "block_diagram")


# ---------------------------------------------------------------- Fig. 3: what the camera sees, and the forces
def vision_figure():
    cap = cv2.VideoCapture(str(VIDEO))
    fps = cap.get(cv2.CAP_PROP_FPS)

    def frame(sec):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(sec * fps))
        return cap.read()[1]

    rest_img, wind_img = frame(2), frame(40)
    low, high = (8, 130, 80), (24, 255, 255)                # the colour range the 10 Dec run used

    def ball(img):
        hsv = cv2.cvtColor(cv2.GaussianBlur(img, (5, 5), 0), cv2.COLOR_BGR2HSV)
        mask = cv2.dilate(cv2.erode(cv2.inRange(hsv, np.array(low), np.array(high)), tb.KERNEL), tb.KERNEL)
        blob = max(cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0], key=cv2.contourArea)
        m = cv2.moments(blob)
        return m["m10"] / m["m00"], m["m01"] / m["m00"], np.sqrt(cv2.contourArea(blob) / np.pi), mask

    bright = lambda img: np.clip(cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(float) * 1.45, 0, 255).astype(np.uint8)
    x0, y0, r0, mask0 = ball(rest_img)
    x1, y1, r1, _ = ball(wind_img)
    fig, ax = plt.subplots(1, 4, figsize=(WIDE, 2.02), width_ratios=[1, 1, 1, 1.12])
    fig.subplots_adjust(0.004, 0.0, 0.996, 0.9, wspace=0.04)
    view = (195, 535, 385, 25)                              # left, right, bottom, top of the crop
    for a, img in ((ax[0], bright(rest_img)), (ax[1], mask0), (ax[2], bright(wind_img))):
        a.imshow(img, cmap="gray")
        a.set(xlim=view[:2], ylim=view[2:], xticks=[], yticks=[])
        for s in a.spines.values():
            s.set_visible(False)
    box = dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.85)
    half = 3 * r0 + 10
    for a, c in ((ax[0], "#ffe100"), (ax[1], "#ffe100")):
        a.add_patch(Rectangle((x0 - half, y0 - half), 2 * half, 2 * half, fill=False, ec=c, lw=0.9, ls="--"))
    ax[0].add_patch(Circle((x0, y0), r0, fill=False, ec="#00d060", lw=1.2))
    ax[0].plot(x0, y0, "+", color="#111111", ms=6, mew=1)
    ax[0].text(x0 + r0 + 4, y0 + 6, "$w$ = 40 mm", fontsize=7, bbox=box)
    ax[0].text(x0 - half + 4, y0 - half + 14, "search window", fontsize=7, bbox=box)
    ax[1].plot(x0, y0, "+", color=SENSOR, ms=7, mew=1.2)
    ax[1].text(x0 + r0 + 5, y0 + 5, "centroid", fontsize=7, color="white")
    ax[2].add_patch(Circle((x1, y1), r1, fill=False, ec="#00d060", lw=1.2))
    ax[2].plot(x0, y0, "+", color="#59a8ff", ms=8, mew=1.4)
    ax[2].annotate("", (x1, y1), (x0, y0), arrowprops=dict(arrowstyle="-|>", color="white", lw=1.3, shrinkA=0, shrinkB=0))
    ax[2].text((x0 + x1) / 2 - 8, (y0 + y1) / 2 + 30, "$d$", fontsize=9, color="white", ha="center")
    ax[2].text(x0 - 10, y0 + 25, "rest", fontsize=7, ha="center", bbox=box)
    for a, title in zip(ax, ("(a) Ball at rest", "(b) Colour mask", "(c) In the wind", "(d) Forces about the hinge")):
        a.set_title(title, pad=3)

    a = ax[3]
    a.set(xlim=(-62, 150), ylim=(-150, 34), aspect="equal", anchor="N")
    a.axis("off")
    th, length = np.radians(38), 114
    bx, by = length * np.sin(th), -length * np.cos(th)
    a.plot([-26, 26], [0, 0], color="#555555", lw=2.4)
    a.add_patch(Polygon([(-7, 0), (7, 0), (0, 9)], color="#555555"))
    a.text(-30, 3, "hinge", fontsize=7, ha="right", va="center")
    a.plot([0, 0], [0, -length], color=GREY, lw=0.8, ls="--")
    a.add_patch(Circle((0, -length), 20, fill=False, ec=GREY, lw=0.8, ls="--"))
    a.plot([0, bx], [0, by], color=INK, lw=1.4)
    a.add_patch(Circle((bx, by), 20, fc="#f9b48f", ec=SENSOR, lw=1.1))
    a.add_patch(Arc((0, 0), 76, 76, theta1=270, theta2=270 + np.degrees(th), lw=0.8, color=INK))
    a.text(14, -50, r"$\theta$", fontsize=9)
    a.text(47, -36, "$L$", fontsize=9)

    def force(p, q, label, at, c):
        a.annotate("", q, p, arrowprops=dict(arrowstyle="-|>", color=c, lw=1.4, shrinkA=0, shrinkB=0))
        a.text(*at, label, fontsize=8, color=c, va="center")

    force((bx, by), (bx + 50, by), "drag", (bx + 33, by + 10), REF)
    force((bx, by), (bx, by - 50), "weight", (bx + 4, by - 44), INK)
    a.annotate("", (bx - 3, by - 2), (2, -length), arrowprops=dict(arrowstyle="<|-|>", color=SENSOR, lw=1, shrinkA=0, shrinkB=0))
    a.text(23, -117, "$d$", fontsize=9, color=SENSOR)
    for y in (-22, -42, -62):
        a.annotate("", (-28, y), (-58, y), arrowprops=dict(arrowstyle="-|>", color=REF, lw=0.9))
    a.text(-43, -13, "wind $v$", fontsize=7.5, color=REF, ha="center")
    save(fig, "vision")


# ---------------------------------------------------------------- Fig. 4: calibration
def calibration_figure():
    fig, ax = plt.subplots(figsize=(COL, 2.35), layout="constrained")
    v = np.linspace(0.6, 10.6, 200)
    ax.fill_between(v, shift_of(v / 1.08), shift_of(v * 1.08).clip(0, 146), color="#ececec", lw=0, label="±8 % in speed")
    ax.plot(v, shift_of(v), color=INK, label=f"law, $K$ = {K_FINAL:.1f} m/s")
    groups = (("10 Dec", ("10Dec1", "10Dec2"), "o", GREY), ("11 Dec", ("11Dec",), "s", GREY),
              ("16 Dec", ("16Dec1", "16Dec2", "16Dec3"), "^", GREY), ("17 Dec, practice", ("17Dec",), "D", SECOND),
              ("17 Dec, demo", ("Demo1", "Demo2"), "o", SENSOR))
    for label, names, mark, c in groups:
        pts = np.concatenate([steady(runs[n][0], runs[n][1], runs[n][2]) for n in names])
        ax.plot(pts[:, 0], pts[:, 1], mark, color=c, ms=4.2 if c != GREY else 3.8, mec="white", mew=0.5, label=label,
                ls="none")
    ax.set(xlim=(0, 10.8), ylim=(0, 130), xlabel="Reference airspeed (m/s)", ylabel="Ball shift $d$ (mm)")
    ax.grid(True)
    ax.legend(loc="upper left", frameon=False, handlelength=1.5, labelspacing=0.3)
    save(fig, "calibration")


# ---------------------------------------------------------------- Fig. 5: the assessed runs
def demo_figure():
    fig, ax = plt.subplots(2, 2, figsize=(WIDE, 2.9), height_ratios=[2.5, 1], sharex="col", layout="constrained")
    for j, (name, path) in enumerate(DEMO_FILES.items()):
        t, ref, est = aligned(path)
        m = in_band(ref)
        top, low = ax[0, j], ax[1, j]
        for a in (top, low):
            a.fill_between(t, 0, 1, where=~m, transform=a.get_xaxis_transform(), color="#e6e6e6", lw=0, step="mid",
                           label="not scored")
            a.grid(True)
        top.plot(t, ref, color=REF, label="pitot reference")
        top.plot(t, est, color=SENSOR, label="this sensor")
        low.axhline(0, color=INK, lw=0.6)
        low.plot(t, np.where(m, est - ref, np.nan), color=SENSOR, lw=0.9)
        s = score(ref, est)
        top.set_title(f"({'ab'[j]}) Run {j + 1}: MSE {s['mse']:.2f} (m/s)$^2$, RMSE {s['rmse']:.2f} m/s, "
                      f"bias {s['bias']:+.2f} m/s", loc="left")
        top.set(ylim=(0, 12.5), yticks=range(0, 13, 2), xlim=(0, t[-1]))
        low.set(ylim=(-2.6, 2.6), yticks=(-2, 0, 2), xlabel="Time (s)")
    ax[0, 0].set_ylabel("Airspeed (m/s)")
    ax[1, 0].set_ylabel("Error (m/s)")
    fig.align_ylabels(ax[:, 0])
    h, l = ax[0, 0].get_legend_handles_labels()
    ax[0, 0].legend(h[1:] + h[:1], l[1:] + l[:1], loc="upper right", ncols=3, frameon=False, handlelength=1.4,
                    columnspacing=1, borderaxespad=0.1)
    save(fig, "demo_runs")


# ---------------------------------------------------------------- Fig. 5: both assessed runs, beside the logger's own screen
def demo_pair_figure():
    fig, ax = plt.subplots(2, 2, figsize=(0.665 * WIDE, 2.7), height_ratios=[2.4, 1], sharex="col", sharey="row",
                           layout="constrained")
    for j, (name, path) in enumerate(DEMO_FILES.items()):
        t, ref, est = aligned(path)
        m = in_band(ref)
        top, low = ax[0, j], ax[1, j]
        for a in (top, low):
            a.fill_between(t, 0, 1, where=~m, transform=a.get_xaxis_transform(), color="#e6e6e6", lw=0, step="mid",
                           label="not scored")
            a.grid(True)
        top.plot(t, ref, color=REF, label="pitot reference")
        top.plot(t, est, color=SENSOR, label="this sensor")
        low.axhline(0, color=INK, lw=0.6)
        low.plot(t, np.where(m, est - ref, np.nan), color=SENSOR, lw=0.9)
        s = score(ref, est)
        top.set_title(f"({'bc'[j]}) Run {j + 1}: MSE {s['mse']:.2f} (m/s)$^2$, bias {s['bias']:+.2f} m/s", loc="left")
        top.set(ylim=(0, 12.5), yticks=range(0, 13, 2), xlim=(0, t[-1]))
        low.set(ylim=(-2.6, 2.6), yticks=(-2, 0, 2), xlabel="Time (s)")
    ax[0, 0].set_ylabel("Airspeed (m/s)")
    ax[1, 0].set_ylabel("Error (m/s)")
    fig.align_ylabels(ax[:, 0])
    h, l = ax[0, 0].get_legend_handles_labels()
    fig.legend(h[1:] + h[:1], l[1:] + l[:1], loc="outside upper center", ncols=3, frameon=False, handlelength=1.4,
               columnspacing=1.2)
    save(fig, "demo_pair")


# ---------------------------------------------------------------- Fig. 5b: run 2 alone, to sit beside the logger's screen
def demo_run2_figure():
    t, ref, est = aligned(DEMO_FILES["Demo2"])
    m = in_band(ref)
    fig, ax = plt.subplots(2, 1, figsize=(0.58 * WIDE, 2.75), height_ratios=[2.6, 1], sharex=True, layout="constrained")
    for a in ax:
        a.fill_between(t, 0, 1, where=~m, transform=a.get_xaxis_transform(), color="#e6e6e6", lw=0, step="mid",
                       label="not scored")
        a.grid(True)
    ax[0].plot(t, ref, color=REF, label="pitot reference")
    ax[0].plot(t, est, color=SENSOR, label="this sensor")
    ax[1].axhline(0, color=INK, lw=0.6)
    ax[1].plot(t, np.where(m, est - ref, np.nan), color=SENSOR, lw=0.9)
    ax[0].set(ylim=(0, 13), yticks=range(0, 13, 2), xlim=(0, t[-1]), ylabel="Airspeed (m/s)")
    ax[1].set(ylim=(-2.6, 2.6), yticks=(-2, 0, 2), xlabel="Time (s)", ylabel="Error (m/s)")
    fig.align_ylabels(ax)
    h, l = ax[0].get_legend_handles_labels()
    ax[0].legend(h[1:] + h[:1], l[1:] + l[:1], loc="upper left", ncols=3, frameon=False, handlelength=1.4,
                 columnspacing=1, borderaxespad=0.1)
    save(fig, "demo_run2")


# ---------------------------------------------------------------- Appendix: the six calibration runs
def calibration_runs_figure():
    names = {"10Dec1": "10 Dec, run 1", "10Dec2": "10 Dec, run 2 (zero corrected)", "11Dec": "11 Dec",
             "16Dec1": "16 Dec, run 1", "16Dec2": "16 Dec, run 2", "16Dec3": "16 Dec, run 3 (shortened)"}
    fig, ax = plt.subplots(3, 2, figsize=(WIDE, 4.6), sharey=True, layout="constrained")
    for a, (n, title) in zip(ax.flat, names.items()):
        t, ref, d = runs[n]
        est = speed(d)
        cut = np.flatnonzero(np.diff(t) > 1) + 1                    # a removed section: break the lines there
        t, ref, est = (np.insert(x.astype(float), cut, np.nan) for x in (t, ref, est))
        a.fill_between(t, 0, 1, where=~in_band(ref) & np.isfinite(ref), transform=a.get_xaxis_transform(), color="#e6e6e6", lw=0,
                       step="mid", label="not scored")
        a.plot(t, ref, color=REF, label="pitot reference")
        a.plot(t, est, color=SENSOR, label=f"this sensor, $K$ = {K_FINAL:.1f} m/s")
        s = score(ref[np.isfinite(ref)], est[np.isfinite(est)])
        a.set_title(f"{title}: MSE {s['mse']:.2f} (m/s)$^2$, bias {s['bias']:+.2f} m/s".replace("-", "\u2212"), loc="left")
        a.set(xlim=(0, t[-1]), ylim=(0, 12.5), yticks=range(0, 13, 4))
        a.grid(True)
    for a in ax[:, 0]:
        a.set_ylabel("Airspeed (m/s)")
    for a in ax[-1]:
        a.set_xlabel("Time (s)")
    h, l = ax[0, 0].get_legend_handles_labels()
    fig.legend(h[1:] + h[:1], l[1:] + l[:1], loc="outside upper center", ncols=3, frameon=False)
    save(fig, "calibration_runs")


# ---------------------------------------------------------------- Fig. 6: where the error comes from
def analysis_figure():
    fig, ax = plt.subplots(1, 4, figsize=(WIDE, 2.05), width_ratios=[1.25, 1, 1, 1.15], layout="constrained")
    a = ax[0]
    a.axhline(0, color=INK, lw=0.6)
    for n in EARLIER + ["17Dec"]:
        p = plateaus[n]
        a.plot(p[:, 0], p[:, 1] - p[:, 0], "o", color="#bdbdbd", ms=3, mec="none", label="earlier runs" if n == "10Dec1" else None)
    for n, c, mark, lab in (("Demo1", SENSOR, "o", "run 1"), ("Demo2", SECOND, "D", "run 2")):
        p = plateaus[n]
        a.plot(p[:, 0], p[:, 1] - p[:, 0], mark, color=c, ms=4, mec="white", mew=0.4, label=lab)
    v = np.linspace(2, 10, 100)
    off = float(metrics["Demo1restafter"])
    a.plot(v, speed(shift_of(v) + off) - v, color=INK, ls="--", lw=0.9, label=f"zero {off:.1f} mm off")
    a.set(xlim=(1.8, 10.3), ylim=(-2, 3), xticks=range(2, 11, 2), yticks=(-2, -1, 0, 1, 2), xlabel="Reference airspeed (m/s)",
          ylabel="Mean error (m/s)")
    a.legend(frameon=False, loc="upper right", ncols=2, handlelength=1.3, columnspacing=0.6, handletextpad=0.4,
             labelspacing=0.25, borderaxespad=0)
    a.set_title("(a) Steady stretches")

    a = ax[1]
    x = np.arange(4)
    for i, (n, c, lab) in enumerate((("Demo1", SENSOR, "run 1"), ("Demo2", SECOND, "run 2"))):
        vals = [float(metrics[f"{n}share{k}"]) for k in "ABCD"]
        bars = a.bar(x + (i - 0.5) * 0.38, vals, 0.36, color=c, label=lab)
        a.bar_label(bars, fmt="%.0f", fontsize=6.5, padding=1)
    a.set(xticks=x, xticklabels=["2–4", "4–6", "6–8", "8–10"], ylim=(0, 82), xlabel="Reference airspeed (m/s)",
          ylabel="Share of squared error (%)")
    a.legend(frameon=False, loc="upper left", handlelength=1, borderaxespad=0)
    a.set_title("(b) Where the error is")

    a = ax[2]
    for i, (n, c) in enumerate((("Demo1", SENSOR), ("Demo2", SECOND))):
        for j, rel in enumerate((CAL_REL, 0.08)):
            bar = a.bar(j + (i - 0.5) * 0.38, cover[n, rel][1], 0.36, color=c)
            a.bar_label(bar, fmt="%.0f", fontsize=6.5, padding=1)
    a.axhline(95, color=INK, lw=0.8, ls="--")
    a.text(-0.42, 97.5, "95 % expected", fontsize=6.5, va="bottom")
    a.set(xticks=(0, 1), xticklabels=["5 %\n(as sent)", "8 %\n(earlier runs)"], ylim=(0, 115), yticks=range(0, 101, 25),
          ylabel="Samples within $2u$ (%)")
    a.set_title("(c) Uncertainty check")

    a = ax[3]
    path = DEMO_FILES["Demo2"]
    t, ref, est = aligned(path)
    st = np.genfromtxt(str(path).replace("aligned", "student"), delimiter=",", skip_header=1, usecols=(1, 5)).T
    start = np.genfromtxt(path, delimiter=",", skip_header=1, usecols=(1,))[0]
    ts = st[0] - start
    a.plot(t, ref, "o-", color=REF, ms=2.4, lw=0.9, label="reference")
    a.plot(ts, st[1], color=SENSOR, label="sensor")
    lag = float(metrics["Demo2lag"])
    a.plot(ts + lag, st[1], color=SENSOR, ls=":", lw=1, label=f"sensor, {lag:.2f} s later")
    a.set(xlim=(88.5, 99.5), ylim=(0, 14.5), yticks=range(0, 11, 2), xlabel="Time (s)", ylabel="Airspeed (m/s)")
    a.legend(frameon=False, loc="upper center", ncols=2, handlelength=1.4, columnspacing=0.8, labelspacing=0.2, borderaxespad=0)
    a.set_title("(d) A pulse in run 2")
    for a in ax:
        a.grid(True, axis="y")
    save(fig, "analysis")


block_diagram()
vision_figure()
calibration_figure()
demo_figure()
demo_pair_figure()
demo_run2_figure()
calibration_runs_figure()
analysis_figure()
out = HERE / "results/metrics.tex"
out.write_text("% Made by make_figures.py: do not edit. Use a number as \\R{name}.\n" + "".join(
    f"\\expandafter\\def\\csname r{k}\\endcsname{{{v.replace('-', '$-$').replace('+', '$+$')}}}\n" for k, v in sorted(metrics.items())))
for k, v in metrics.items():
    print(f"{k:18} {v}")
