"""Plot both demo runs and score them against the tunnel over 2-10 m/s."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE = Path(__file__).parent
LOW, HIGH = 2.0, 10.0
TUNNEL, SENSOR = "#257de0", "#f47230"
INK, MUTED, GRID = "#191919", "#666666", "#e4e4e4"

plt.rcParams.update({"font.size": 10, "text.color": INK, "axes.labelcolor": MUTED,
                     "xtick.color": MUTED, "ytick.color": MUTED, "axes.edgecolor": "#bbbbbb",
                     "axes.spines.top": False, "axes.spines.right": False})

files = sorted(HERE.glob("Group6_log*_aligned.csv"))
fig, axes = plt.subplots(2, 2, figsize=(12, 7.6), width_ratios=[2.5, 1], layout="constrained")

for number, (path, (trace, parity)) in enumerate(zip(files, axes), 1):
    epoch, tunnel, sensor = np.genfromtxt(path, delimiter=",", skip_header=1, usecols=(1, 2, 3)).T
    t = epoch - epoch[0]
    scored = (tunnel >= LOW) & (tunnel <= HIGH)
    error = (sensor - tunnel)[scored]
    mse, bias = np.mean(error ** 2), error.mean()
    print(f"Run {number}: MSE {mse:.3f} (m/s)^2, RMSE {mse ** 0.5:.3f} m/s, "
          f"bias {bias:+.3f} m/s, {scored.sum()} of {len(t)} samples")

    trace.fill_between(t, 0, 1, where=~scored, transform=trace.get_xaxis_transform(),
                       color="#f0f0f0", linewidth=0, step="mid", label="Not scored (outside 2–10 m/s)")
    trace.plot(t, tunnel, color=TUNNEL, lw=2, label="Wind tunnel")
    trace.plot(t, sensor, color=SENSOR, lw=2, label="Our sensor")
    trace.set(xlim=(0, t[-1]), ylim=(0, 12.5), ylabel="Airspeed (m/s)")
    trace.set_title(f"Run {number}:  MSE {mse:.2f} (m/s)²,  RMSE {mse ** 0.5:.2f} m/s,  mean error {bias:+.2f} m/s",
                    loc="left", fontsize=11, fontweight="bold")

    parity.plot([LOW, HIGH], [LOW, HIGH], color=MUTED, lw=1.2, ls="--")
    parity.scatter(tunnel[scored], sensor[scored], s=16, color=SENSOR, alpha=0.45, linewidths=0)
    parity.set(xlim=(1.5, 10.5), ylim=(0, 12.5), ylabel="Our sensor (m/s)")
    parity.set_title(f"Run {number}: scored samples", loc="left", fontsize=11, fontweight="bold")
    parity.text(10.3, 0.5, "dashed line = perfect match", color=MUTED, fontsize=9, ha="right")
    for ax in (trace, parity):
        ax.grid(color=GRID, lw=0.7)
        ax.set_axisbelow(True)

axes[1, 0].set_xlabel("Time (s)")
axes[1, 1].set_xlabel("Wind tunnel (m/s)")
handles, labels = axes[0, 0].get_legend_handles_labels()
fig.legend(handles[1:] + handles[:1], labels[1:] + labels[:1], loc="outside upper left", ncols=3, frameon=False)
fig.savefig(HERE / "demo_runs.png", dpi=200)
