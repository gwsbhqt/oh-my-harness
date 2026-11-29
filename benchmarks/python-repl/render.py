# /// script
# requires-python = ">=3.10"
# dependencies = ["matplotlib>=3.7,<4"]
# ///
"""绘制仓库记录的每轮成绩。"""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib import font_manager

STYLES = {
    "pass": ("#006e60", "o", "通过"),
    "fail": ("#b44829", "X", "未通过"),
    "unknown": ("#69617b", "D", "未判分"),
    "absent": ("#9ca8b0", "_", "未收件"),
}


def render(record, destination):
    installed = {item.name for item in font_manager.fontManager.ttflist}
    preferred = [
        "PingFang SC",
        "Noto Sans CJK SC",
        "Source Han Sans SC",
        "Microsoft YaHei",
        "Heiti TC",
        "Songti SC",
        "Arial Unicode MS",
    ]
    font = next((name for name in preferred if name in installed), None)
    if font is None:
        raise ValueError("绘制中文成绩图需要中文字体，例如 Noto Sans CJK SC")
    plt.rcParams["font.family"] = [font, "DejaVu Sans"]
    runs = record["runs"]
    hosts = list(dict.fromkeys(r["host"] for r in runs))
    if not hosts:
        raise ValueError("no runs to plot")
    height = max(2.2, 1.5 + 0.42 * len(runs) + 0.7 * len(hosts))
    figure, axes = plt.subplots(
        len(hosts),
        1,
        figsize=(11.5, height),
        squeeze=False,
        gridspec_kw={
            "height_ratios": [sum(r["host"] == h for r in runs) for h in hosts]
        },
    )
    labels = {"standard": "标准", "repl": "REPL"}
    for axis, host in zip(axes[:, 0], hosts):
        rows = sorted(
            (r for r in runs if r["host"] == host),
            key=lambda r: (r["campaign"], r["mode"] != "standard"),
        )
        axis.set_title(host.upper(), loc="left", fontweight="normal", fontsize=13, pad=10)
        axis.set_xticks(range(1, 17))
        axis.xaxis.tick_top()
        axis.set_yticks(
            range(len(rows)), [f"{r['campaign']}   {labels[r['mode']]}" for r in rows]
        )
        for y, row in enumerate(rows):
            scores = {t["turn"]: t.get("passed") for t in row["turns"]}
            for turn in range(1, 17):
                if turn not in scores:
                    state = "absent"
                elif scores[turn] is None:
                    state = "unknown"
                else:
                    state = "pass" if scores[turn] else "fail"
                color, symbol, _ = STYLES[state]
                axis.scatter(
                    turn, y, c=color, marker=symbol, s=72, linewidths=1.6, zorder=2
                )
            if y and rows[y - 1]["campaign"] != row["campaign"]:
                axis.axhline(y - 0.5, color="#e0e6e8", linewidth=0.8, zorder=0)
            passed = sum(v is True for v in scores.values())
            graded = sum(v is not None for v in scores.values())
            axis.text(
                16.8,
                y,
                f"{passed}/{graded}" if graded else "—",
                va="center",
                ha="left",
                fontsize=9,
                color="#31424a",
            )
        axis.set_xlim(0.35, 18.0)
        axis.set_ylim(len(rows) - 0.35, -0.65)
        axis.tick_params(axis="both", length=0, labelsize=9, pad=5, colors="#31424a")
        for spine in axis.spines.values():
            spine.set_visible(False)
    handles = [
        Line2D([0], [0], marker=s, markersize=7, linestyle="none", color=c, label=label)
        for c, s, label in STYLES.values()
    ]
    figure.legend(handles=handles, ncol=4, loc="lower center", frameon=False)
    figure.suptitle(
        "DSH 与 AGY 的逐轮成绩",
        x=0.02,
        y=0.995,
        ha="left",
        fontsize=17,
        fontweight="normal",
        color="#20343d",
    )
    figure.tight_layout(rect=(0, 0.06, 1, 0.95), h_pad=1.5)
    figure.savefig(destination, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(figure)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(json.loads(args.record.read_text(encoding="utf-8")), args.output)
