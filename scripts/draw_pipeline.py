#!/usr/bin/env python3
"""Draw the analysis pipeline as a figure for the slides and report.

    python scripts/draw_pipeline.py [--out-dir results]

Writes figures/analysis_pipeline.png: four steps left to right, what each does, the
output of each, and the scoring rule. Session and site counts are read from the
cleaned measurements, so rerun this after adding data.
"""
import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

import common
import config as cfg
from common import INK, INK_MUTED

STEP_FILL, OUT_FILL, OUT_EDGE = "#1F5C9E", "#EEF3F9", "#C6DBEF"
LIGHT = "#F3F5F7"


def steps(n_sessions, n_sites, n_carriers):
    return [
        ("Download data", "FCC coverage claims,\ncity boundary\nand roads (Census)",
         "FCC hexagons for\nAlbuquerque"),
        ("Clean measurements", "one location per visit,\ngroup visits into sites,\n"
                               "one visit per time of day",
         f"{n_sessions} sessions, {n_sites} sites\n(morning, day, evening)"),
        ("Compare to FCC claim", "meets the tier?\nmargin (Mbps)",
         "met or missed, for each\nsession and tier"),
        ("Maps", "claimed vs.\nmeasured",
         f"{2 * n_carriers} carrier maps,\n{n_sites} site maps"),
    ]


def draw(items):
    fig, ax = plt.subplots(figsize=(16, 6.2))
    ax.set_xlim(0, 16)
    ax.set_ylim(0, 6.2)
    ax.axis("off")

    w, gap, x0 = 3.2, 0.85, 0.35      # 4 boxes + 3 gaps = 15.7, inside the 16-wide canvas
    for i, (title, does, output) in enumerate(items):
        x = x0 + i * (w + gap)
        # Step box (dark) with its title and what it does
        ax.add_patch(FancyBboxPatch((x, 3.05), w, 2.55, boxstyle="round,pad=0,rounding_size=0.18",
                                    facecolor=STEP_FILL, edgecolor="none"))
        ax.text(x + w / 2, 5.05, title, ha="center", va="center", fontsize=17,
                fontweight="bold", color=LIGHT)
        ax.text(x + w / 2, 4.0, does, ha="center", va="center", fontsize=14,
                color=LIGHT, linespacing=1.4)
        # Output box (light) under it
        ax.add_patch(FancyBboxPatch((x, 1.25), w, 1.45, boxstyle="round,pad=0,rounding_size=0.18",
                                    facecolor=OUT_FILL, edgecolor=OUT_EDGE, linewidth=1.5))
        ax.text(x + 0.22, 2.42, "OUTPUT", ha="left", va="center", fontsize=10.5,
                fontweight="bold", color=INK_MUTED)
        ax.text(x + w / 2, 1.82, output, ha="center", va="center", fontsize=14,
                color=INK, linespacing=1.35)
        # Arrow to the next step
        if i < len(items) - 1:
            ax.add_patch(FancyArrowPatch((x + w + 0.12, 4.32), (x + w + gap - 0.12, 4.32),
                                         arrowstyle="-|>", mutation_scale=26, linewidth=2.4,
                                         color=INK_MUTED))

    ax.text(x0, 0.55, "A session meets a tier if download and upload both reach the claimed "
                      "minimum on that technology or better (5G also counts for 4G).",
            ha="left", va="center", fontsize=14, color=INK)
    fig.tight_layout(pad=0.4)
    return fig


def main():
    ap = argparse.ArgumentParser(description="Draw the analysis pipeline figure.")
    ap.add_argument("--out-dir", type=Path, default=cfg.RESULTS,
                    help="figure goes in <out-dir>/figures (default: results/)")
    args = ap.parse_args()

    sessions = pd.read_csv(common.require(cfg.MEASUREMENTS_CSV,
                                          "run: python scripts/clean_measurements.py"))
    items = steps(len(sessions), sessions["site"].nunique(), sessions["carrier"].nunique())
    common.save_figure(draw(items), args.out_dir / "figures" / "analysis_pipeline.png")


if __name__ == "__main__":
    main()
