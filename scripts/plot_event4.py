"""Draw the event-four diagnostic from the archived six-hourly series."""
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

from scripts.plot_evidence import rows


def main():
    fonts = {f.name for f in font_manager.fontManager.ttflist}
    font = next((f for f in ("Microsoft YaHei", "Noto Sans CJK SC", "SimHei") if f in fonts), None)
    if font is None:
        raise SystemExit("Install Microsoft YaHei or Noto Sans CJK SC before plotting.")
    plt.rcParams.update({"font.family": font, "pdf.fonttype": 42, "font.size": 9,
                         "axes.spines.top": False, "axes.spines.right": False})
    data = rows("event4_hydrograph.csv")
    # Show the rainfall and passage of the crest; the table covers all 40 time steps.
    selected = [r for r in data if "2023-08-28 18" <= r["time"] < "2023-09-01 01"]
    x = range(len(selected))
    def column(name):
        return [float(row[name]) for row in selected]

    fig, (rain, flow, residual) = plt.subplots(3, sharex=True, figsize=(7.0, 4.2),
        gridspec_kw={"height_ratios": [1, 2.8, 1.45]}, layout="constrained")
    rain.bar(x, column("rain_mm"), width=.65, color="#718293", edgecolor="#334457", linewidth=.55)
    rain.set(ylabel="雨量 (mm)", yticks=[0, 20, 40])
    flow.plot(x, column("channel_inflow"), "--", color="#536473", label="模型河道入流", lw=1.5)
    flow.plot(x, column("baseline"), "-", color="#163e68", lw=1.9, label="出口基线")
    flow.plot(x, column("observed"), "o", ms=4, mfc="white", mec="#161616", label="出口实测")
    flow.set(ylabel="流量 (m³/s)", yticks=[0, 200, 400, 600])
    flow.legend(frameon=False, loc="upper right", fontsize=8)
    residual.axhline(0, color="#303030", lw=.7)
    for name, style, color, label in (("baseline", "-o", "#163e68", "基线残差"),
                                      ("rolling", "--^", "#985128", "滚动残差")):
        errors = [float(r[name])-float(r["observed"]) for r in selected]
        residual.plot(x, errors, style, ms=3.4, mfc="white", lw=1.25, color=color, label=label)
    residual.legend(frameon=False, loc="upper right", fontsize=8)
    residual.set(ylabel="残差 (m³/s)", yticks=[-10, 0, 10], ylim=(-16, 18))
    ticks = [i for i,r in enumerate(selected) if r["time"][11:13] in ("00","12")]
    residual.set_xticks(ticks, [datetime.fromisoformat(selected[i]["time"]).strftime("%m/%d\n%H时")
                                for i in ticks], fontsize=8)
    for ax in (rain, flow, residual):
        ax.grid(axis="y", color="#dedede", lw=.5)
        ax.set_axisbelow(True)
        ax.set_xlim(-.55, len(selected)-.45)
    target = Path(__file__).resolve().parents[1] / "docs/figures/event4.pdf"
    fig.savefig(target, metadata={"CreationDate": None, "ModDate": None})
    plt.close(fig)


if __name__ == "__main__":
    main()
