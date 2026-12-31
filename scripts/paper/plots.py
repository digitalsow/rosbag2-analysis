"""Figures for the maritime trial overview. Use trial.py first for the map and geometry."""

import argparse
import json
import os
from pathlib import Path

from scripts.paper import require_checks


def main():
    require_checks()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output",
        type=Path,
        help="Private study directory with checks.json and motion and speed CSVs",
    )
    parser.add_argument("--world", type=Path, help="Also draw the scene with this map directory")
    args = parser.parse_args()
    root = args.output
    figs = root / "figures"
    figs.mkdir(exist_ok=True)
    build = root / "build"
    build.mkdir(exist_ok=True)
    os.environ["MPLCONFIGDIR"] = str(build / "mpl")
    import matplotlib as mpl

    mpl.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import pandas as pd
    from matplotlib.lines import Line2D
    from matplotlib.patches import Polygon

    mpl.rcParams.update(
        {
            "pdf.fonttype": 42,
            "font.family": "DejaVu Sans",
            "font.size": 8.3,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.spines.left": False,
            "axes.spines.bottom": False,
            "xtick.major.size": 0,
            "ytick.major.size": 0,
            "xtick.labelsize": 7.4,
            "ytick.labelsize": 7.4,
            "axes.titleweight": "bold",
            "axes.labelsize": 8,
            "axes.titlesize": 8.9,
            "text.color": "#193349",
            "axes.labelcolor": "#193349",
            "xtick.color": "#193349",
            "ytick.color": "#193349",
        }
    )
    navy = "#163B5D"
    blue = "#1459A0"
    teal = "#00796D"
    rust = "#BD4718"
    violet = "#673991"
    light = "#D6DEE5"

    def save(f, name):
        f.savefig(
            figs / (name + ".pdf"),
            bbox_inches="tight",
            pad_inches=0.045,
            dpi=480,
            metadata={"CreationDate": None, "ModDate": None},
        )
        f.savefig(build / (name + ".png"), bbox_inches="tight", pad_inches=0.045, dpi=170)
        plt.close(f)

    ck = json.loads((root / "checks.json").read_text())
    # Fixed extrinsics, shown without assuming the shape of the hull.
    fig, ax = plt.subplots(figsize=(3.42, 1.35))
    ax.set_aspect("equal")
    ax.set_xlim(-2.2, 16.3)
    ax.set_ylim(-3.1, 3.8)
    ax.plot([-0.65, 15.4], [0, 0], lw=0.8, color="#7296A4", ls="--")
    ax.annotate("", (15.9, 0), (14.6, 0), arrowprops={"color": navy, "arrowstyle": "->", "lw": 1.1})
    for x, l in [(2.2, "Stern"), (13.65, "Bow")]:
        ax.scatter(x, 0, s=19, c=navy, marker="D", zorder=4)
    ax.text(7.92, 0.4, "GNSS baseline", ha="center", fontsize=7.6)
    ax.plot([2.2, 13.65], [0, 0], lw=1, c=navy)
    ax.text(7.92, -0.93, "11.45 m", ha="center", fontsize=7.6)
    for sensor, text, tx, ty, col in [
        ("aft", "Aft", -0.92, -2.36, rust),
        ("right", "Starboard", 4.25, -2.36, violet),
        ("front", "Forward", 13.65, -2.36, blue),
        ("left", "Port", 0.05, 2.77, teal),
        ("long_range_left", "Long-range port", 8.4, 2.77, teal),
    ]:
        x, y, z = ck["mounts"]["lidar_" + sensor]
        ax.plot([x, tx], [y, ty + (0.53 if ty < 0 else -0.53)], color=col, lw=0.8)
        ax.text(tx, ty, text, ha="center", va="center", color=col, fontsize=7.3, weight="bold")
        ax.scatter(
            x,
            y,
            marker="o" if sensor != "long_range_left" else "s",
            s=13,
            fc=col,
            ec="white",
            lw=0.4,
            zorder=3,
        )
    ax.axis("off")
    save(fig, "mounts")
    ss = pd.read_csv(root / "speed.csv")
    ms = pd.read_csv(root / "motion.csv")
    fig, (a, b) = plt.subplots(
        2, 1, sharex=True, figsize=(3.46, 2.17), gridspec_kw={"height_ratios": [1.4, 1]}
    )
    fig.subplots_adjust(hspace=0.16)
    for ax in [a, b]:
        ax.set_xlim(0, 115)
        ax.grid(axis="y", color=light, lw=0.6)
    a.plot(ss.t_s, ss.v, ".", color="#8A9DA8", ms=0.7, alpha=0.72, rasterized=True)
    a.plot(ms.t_s, ms.v, c=blue, lw=1.6)
    a.set_ylim(-0.12, 3.25)
    a.set_yticks([0, 1, 2, 3])
    a.set_ylabel("Speed (m/s)")
    a.text(
        4.5,
        2.72,
        "Peak 86 m/s",
        color=rust,
        fontsize=7.4,
        bbox=dict(facecolor="white", alpha=0.9, edgecolor="none", pad=0.8),
    )
    a.annotate(
        "",
        (ss.loc[ss.v.idxmax(), "t_s"], 3.23),
        (ss.loc[ss.v.idxmax(), "t_s"], 2.55),
        arrowprops=dict(color=rust, arrowstyle="-|>", lw=1),
    )
    a.legend(
        handles=[
            Line2D([], [], color="#8A9DA8", lw=0, marker=".", markersize=7, label="Position steps"),
            Line2D([], [], color=blue, lw=1.6, label="Smoothed speed"),
        ],
        loc="lower center",
        bbox_to_anchor=(0.50, 1.01),
        frameon=False,
        ncol=2,
        fontsize=7.5,
        handlelength=1.6,
        columnspacing=1.5,
    )
    b.axhline(0, color=navy, lw=0.65)
    b.plot(ms.t_s, ms.acc, c=teal, lw=1)
    b.set_xticks(np.arange(0, 115, 20))
    b.set_xlabel("Elapsed time (s)")
    b.set_ylabel("Rate of change\n(m/s²)")
    save(fig, "speed")
    if args.world is None:
        return
    scene = np.load(build / "scene.npz")
    water = args.world / "network/waters.json"
    shapes = json.loads(water.read_bytes())["waters"]
    center = scene["center"]
    track = scene["track"]
    course = scene["course"]
    fig, (a, b) = plt.subplots(1, 2, figsize=(7.1, 2.35), gridspec_kw={"width_ratios": [1.52, 1]})
    fig.subplots_adjust(wspace=0.055, left=0.01, right=0.99, top=0.88, bottom=0.07)

    def mapbase(ax, c, width, height, scale):
        x, y = c
        ax.set(
            xlim=(x - width / 2, x + width / 2),
            ylim=(y - height / 2, y + height / 2),
            xticks=[],
            yticks=[],
        )
        ax.set_aspect("equal")
        ax.set_facecolor("#F0F0EA")
        for s in shapes:
            p = np.array(s["outline"])
            if (
                p[:, 0].min() > x + width / 2
                or p[:, 1].min() > y + height / 2
                or p[:, 0].max() < x - width / 2
                or p[:, 1].max() < y - height / 2
            ):
                continue
            for ring, col in [(p, "#B4DCE9")] + [(np.array(h), "#F0F0EA") for h in s["holes"]]:
                ax.add_patch(Polygon(ring, ec="#78ABC1", fc=col, lw=0.45, closed=True))
        x0 = x - width * (0.45 if width < 1000 else 0.19)
        y0 = y - height * 0.422
        ax.plot([x0, x0 + scale], [y0, y0], c=navy, lw=1.4, zorder=5)
        ax.text(
            x0 + scale / 2,
            y0 + 0.029 * height,
            f"{scale} m",
            ha="center",
            fontsize=7,
            zorder=6,
            bbox=dict(facecolor="#F0F0EA", edgecolor="none", pad=0.35),
        )
        ax.text(
            0.95,
            0.90,
            "N",
            transform=ax.transAxes,
            ha="center",
            va="center",
            size=7.4,
            weight="bold",
        )
        ax.annotate(
            "",
            (0.95, 0.85),
            (0.95, 0.71),
            xycoords="axes fraction",
            arrowprops=dict(arrowstyle="-|>", lw=0.85, color=navy),
        )

    mapbase(a, (-1090, -224), 3550, 1660, 500)
    mapbase(b, center, 197, 132, 25)
    a.set_title("(a)  Recorded route and two review points", loc="left", pad=6)
    b.set_title("(b)  LiDAR near 11:10 UTC", loc="left", pad=6)
    a.plot(*track.T, c=teal, lw=1.3, solid_capstyle="round")
    for (x, y), lab, xy in zip(
        [scene["examples"][0], center], ["10:46", "11:10"], [(-2040, -790), (-730, 334)]
    ):
        a.scatter(x, y, c=navy, s=17, edgecolors="white", linewidths=0.55, zorder=6)
        a.annotate(
            lab,
            (x, y),
            xy,
            arrowprops=dict(arrowstyle="-", lw=0.72, color=navy),
            fontsize=8,
            ha="center",
            va="center",
            weight="bold",
            bbox=dict(facecolor="white", alpha=0.9, edgecolor="none", pad=1.5),
        )
    handles = []
    for key, lab, col in [
        ("right", "Starboard", violet),
        ("front", "Forward", blue),
        ("aft", "Aft", rust),
    ]:
        p = scene["lidar_" + key]
        b.scatter(*p.T, c=col, s=0.48, alpha=0.76, lw=0, rasterized=True)
        handles.append(Line2D([], [], color=col, marker="o", ms=4, lw=0, label=lab))
    b.annotate(
        "",
        center + 13 * course,
        center - 2.2 * course,
        arrowprops=dict(arrowstyle="-|>", color="white", lw=3),
    )
    b.annotate(
        "",
        center + 13 * course,
        center - 2.2 * course,
        arrowprops=dict(arrowstyle="-|>", color=navy, lw=1.1),
    )
    b.legend(
        handles=handles,
        ncol=3,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.02),
        frameon=False,
        fontsize=7.1,
        borderaxespad=0,
        handlelength=0.74,
        handletextpad=0.22,
        columnspacing=0.8,
    )
    a.text(
        0,
        -0.116,
        "Water areas © OpenStreetMap contributors (ODbL)",
        transform=a.transAxes,
        fontsize=7.3,
        color="#385064",
    )
    save(fig, "waterway")


if __name__ == "__main__":
    main()
