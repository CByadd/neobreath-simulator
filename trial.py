"""In-silico trial: the same virtual babies, manual nurse vs NeoBreath auto control.

Run: python trial.py --babies 100 --hours 24
Writes results/trial_summary.md and results/trial_chart.png.
"""
import argparse
import pathlib
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import neobreath_sim as s

ap = argparse.ArgumentParser()
ap.add_argument("--babies", type=int, default=100)
ap.add_argument("--hours", type=float, default=24)
ap.add_argument("--seed", type=int, default=2026)
args = ap.parse_args()

out = pathlib.Path(__file__).parent / "results"
out.mkdir(exist_ok=True)

runs = {}
for name, policy in [("Manual nurse", s.ManualNurse(args.babies, seed=args.seed + 1)),
                     ("NeoBreath auto", s.AutoController(args.babies))]:
    print(f"simulating {name}: {args.babies} babies x {args.hours} h ...", flush=True)
    spo2, fio2 = s.simulate(policy, s.VirtualBaby(args.babies, seed=args.seed), args.hours)
    runs[name] = (spo2, fio2, s.metrics(spo2, fio2))

# ---- summary table: median [IQR] across babies
names = list(runs)
rows = ["| Measure (per baby) | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
for key in runs[names[0]][2]:
    cells = []
    for n in names:
        v = runs[n][2][key]
        q1, med, q3 = np.percentile(v, [25, 50, 75])
        cells.append(f"{med:.1f} [{q1:.1f}–{q3:.1f}]")
    rows.append(f"| {key} | " + " | ".join(cells) + " |")
summary = "\n".join([
    f"# NeoBreath in-silico trial",
    f"",
    f"{args.babies} virtual preterm babies × {args.hours:g} h each, seed {args.seed}. "
    f"Both policies face identical babies and events. Target SpO2 90–95%.",
    f"Values are median [interquartile range] across babies.",
    f"",
    *rows,
    f"",
    f"Teaching-level physiology model: shows controller behaviour, not clinical outcomes.",
])
(out / "trial_summary.md").write_text(summary, encoding="utf-8")
print(summary)

# ---- chart: same palette as the deck and the simulator (SpO2 blue, FiO2 amber, target band green)
NAVY, SLATE, LINE, SPO2_C, FIO2_C, BAND_C = "#0B1F3A", "#5B6B7F", "#C9D8E6", "#1F78C1", "#D97706", "#4ADE9C"
plt.rcParams.update({"font.family": ["Google Sans", "Segoe UI", "DejaVu Sans"], "font.size": 10,
                     "axes.edgecolor": LINE, "axes.labelcolor": SLATE, "xtick.color": SLATE, "ytick.color": SLATE,
                     "axes.titlecolor": NAVY, "axes.titlesize": 11, "axes.titleweight": "bold", "axes.titlelocation": "left",
                     "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": "#E8EEF4"})
fig = plt.figure(figsize=(13, 8), facecolor="white")
gs = fig.add_gridspec(2, 6, hspace=0.45, wspace=0.6)
keys = ["in target (%)", "above target on O2 (%)", "below 85% (%)"]
for i, key in enumerate(keys):
    ax = fig.add_subplot(gs[0, 2 * i:2 * i + 2])
    bp = ax.boxplot([runs[n][2][key] for n in names], tick_labels=["Manual nurse", "NeoBreath auto"], widths=0.45,
                    patch_artist=True, medianprops={"color": NAVY, "lw": 2}, flierprops={"markeredgecolor": SLATE, "ms": 4},
                    whiskerprops={"color": SLATE}, capprops={"color": SLATE})
    for patch, c in zip(bp["boxes"], ["#E3E9F0", "#CFE6F7"]):
        patch.set(facecolor=c, edgecolor=SLATE)
    ax.set_title(f"Time {key.replace(' (%)', '')}, % per baby")
    ax.grid(axis="x", visible=False)

t = np.arange(min(2 * 3600, len(runs[names[0]][0]))) / 60
for j, name in enumerate(names):
    spo2, fio2, _ = runs[name]
    ax = fig.add_subplot(gs[1, 3 * j:3 * j + 3])
    ax.axhspan(90, 95, color=BAND_C, alpha=0.25, lw=0)
    ax.plot(t, spo2[: len(t), 0], color=SPO2_C, lw=1)
    ax.plot(t, 100 * fio2[: len(t), 0], color=FIO2_C, lw=1)
    ax.set_ylim(15, 100)
    ax.set_xlabel("minutes")
    ax.set_title(f"{name}, baby #1, first 2 h")
    ax.text(0.99, 0.62, "SpO₂ %", color=SPO2_C, transform=ax.transAxes, ha="right", fontsize=9)
    ax.text(0.99, 0.08, "FiO₂ %", color=FIO2_C, transform=ax.transAxes, ha="right", fontsize=9)
fig.text(0.01, 0.985, f"In-silico trial: {args.babies} virtual babies × {args.hours:g} h, identical events for both policies. "
         "Simulation, not clinical data.", color=SLATE, va="top", fontsize=10)
fig.savefig(out / "trial_chart.png", dpi=130, bbox_inches="tight")
print(f"saved {out / 'trial_summary.md'} and {out / 'trial_chart.png'}")
