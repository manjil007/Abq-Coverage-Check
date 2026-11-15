#!/usr/bin/env python3
"""Map the tier the FCC claims next to the tier we measured, coloured like the FCC map.

    python scripts/make_maps.py [--csv measurements/cellwatch_measurements.csv]
                                [--out-dir results]

Writes:
  figures/map_overview.png         whole city, one row per carrier: FCC claims | we measured
  figures/map_sites.png            the same two panels zoomed to each measured hexagon
  tables/claimed_vs_measured.csv   claimed and measured level for each measured hexagon

Levels: 3 = 5G-NR 35/3, 2 = 5G-NR 7/1, 1 = 4G LTE 5/1, 0 = measured but below 4G LTE
5/1 (or no service). A tier counts as reached only if download AND upload meet it AND
the phone was on that technology: the rule compare_measurements.py uses, applied
without regard to what was claimed.

The outlined hexagon contains the measurement. The paler hexagons around it, out to
BUFFER_M, are NOT measurements: they only show the neighbourhood the result plausibly
speaks for. Treat them as a guide to the eye, not as evidence about those hexagons.
"""
import argparse
from pathlib import Path

import geopandas as gpd
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import pandas as pd

import common
import config as cfg
from common import INK, fmt_mbps

BUFFER_M = 600    # hexagons within this distance of a measurement get the pale tint
ZOOM_M = 1200     # half-width of each site zoom

LEVELS = {3: "5G-NR 35/3", 2: "5G-NR 7/1", 1: "4G LTE 5/1", 0: "measured below 4G LTE 5/1"}
# Light-to-dark ramp by level; 0 gets a warm hue so a miss stands out.
LEVEL_COLOR = {3: "#1f5c9e", 2: "#6aaed6", 1: "#c6dbef", 0: "#e8a33d"}
BASE = "#ededea"        # FCC grid with nothing claimed or measured
CITY_FILL = "#e6d9a8"   # inside the Albuquerque city limits
ROAD = "#8c8a85"


def measured_level(dl, ul, tech):
    """Highest tier whose download/upload minimums are met on a technology that can
    carry it (0 if none)."""
    best = 0
    rank = common.tech_rank(tech)
    for tier, (d, u) in cfg.TIER_MIN.items():
        if dl >= d and ul >= u and rank is not None and rank >= cfg.TIER_TECH[tier]:
            best = max(best, cfg.TIER_LEVEL[tier])
    return best


def build_plan(sess, claims):
    """Which hexagons to colour, and how, for each carrier.

    Returns (plan, grid, own, points): plan has one row per carrier and hexagon with
    the claimed and measured level; grid is the hexagon grid in UTM; own is the
    hexagon each session is in; points are the sessions in UTM.
    """
    # Sessions with both speeds: a missing test is not a slow test, so a session missing
    # either cannot be placed on the tier scale.
    pts = sess.dropna(subset=["download", "upload"]).copy()
    pts["level"] = [measured_level(r.download, r.upload, r.technology)
                    for r in pts.itertuples()]
    points = gpd.GeoDataFrame(pts, geometry=gpd.points_from_xy(pts["lon"], pts["lat"]),
                              crs="EPSG:4326").to_crs(cfg.UTM13N)

    # Shared hexagon grid: any carrier's file supplies the shape for a given id.
    grid = claims.drop_duplicates("h3_res9_id")[["h3_res9_id", "geometry"]].to_crs(cfg.UTM13N)
    grid["centroid"] = grid.geometry.centroid

    # Best claimed level per carrier and hexagon (outdoor stationary: every row counts).
    claimed_best = (claims.assign(level=claims["tier"].map(cfg.TIER_LEVEL))
                    .groupby(["carrier", "h3_res9_id"])["level"].max().rename("claimed")
                    .reset_index())

    own = gpd.sjoin(points, grid[["h3_res9_id", "geometry"]], how="left", predicate="within")
    own = own.rename(columns={"h3_res9_id": "own_hex"})[["session_id", "carrier", "level",
                                                         "own_hex"]]

    near_rows = []
    for r in points.itertuples():
        d = grid["centroid"].distance(r.geometry)
        for hid in grid.loc[d <= BUFFER_M, "h3_res9_id"]:
            near_rows.append({"session_id": r.session_id, "carrier": r.carrier, "h3_res9_id": hid})
    near = pd.DataFrame(near_rows, columns=["session_id", "carrier", "h3_res9_id"])

    # Where sessions overlap, the measured hexagon wins; otherwise take the lowest level
    # in range (a pale tint should never look better than any nearby result).
    measured = (own.dropna(subset=["own_hex"]).groupby(["carrier", "own_hex"])["level"].median()
                .apply(lambda v: int(v)).rename("measured").reset_index()
                .rename(columns={"own_hex": "h3_res9_id"}))
    tint = (near.merge(own[["session_id", "level"]], on="session_id")
            .groupby(["carrier", "h3_res9_id"])["level"].min().rename("tint").reset_index())

    plan = (tint.merge(measured, on=["carrier", "h3_res9_id"], how="left")
            .merge(claimed_best, on=["carrier", "h3_res9_id"], how="left"))
    plan["claimed"] = plan["claimed"].fillna(0).astype(int)
    plan["is_measured"] = plan["measured"].notna()
    plan["measured"] = plan["measured"].fillna(plan["tint"]).astype(int)
    return plan, grid, own, points


def draw(ax, hexes, col, grid):
    """Colour the hexagons in `hexes` by column `col` ("claimed" or "measured")."""
    g = gpd.GeoDataFrame(hexes.merge(grid[["h3_res9_id", "geometry"]], on="h3_res9_id"),
                         geometry="geometry", crs=cfg.UTM13N)
    for lvl in (0, 1, 2, 3):
        if col == "claimed" and lvl == 0:
            continue    # like the FCC map: no claim, no colour
        # FCC claims are real data in every hexagon, so only the measured panel gets a
        # pale buffer.
        for measured_flag, alpha in ((True, 1.0), (False, 1.0 if col == "claimed" else 0.45)):
            sub = g[(g[col] == lvl) & (g["is_measured"] == measured_flag)]
            if len(sub):
                # Outline the measured hexagon so it stands out from a same-colour buffer.
                outline = measured_flag and col == "measured"
                sub.plot(ax=ax, color=LEVEL_COLOR[lvl], alpha=alpha,
                         linewidth=1.2 if outline else 0.3,
                         edgecolor=INK if outline else "white")


def frame(ax, city, roads, extent):
    # Shade the city, not just its outline: the limits are jagged on the north and west
    # sides, and with lines alone you cannot tell which side is inside.
    city.plot(ax=ax, color=CITY_FILL, alpha=0.55, linewidth=0, zorder=0.5)
    city.boundary.plot(ax=ax, color=INK, linewidth=0.8)
    # Roads above the hexagons (zorder 4), or the opaque base grid hides them.
    roads.cx[extent[0]:extent[2], extent[1]:extent[3]].plot(
        ax=ax, color=ROAD, linewidth=0.9, alpha=0.7, zorder=4)
    ax.set_xlim(extent[0], extent[2])
    ax.set_ylim(extent[1], extent[3])
    ax.set_xticks([])
    ax.set_yticks([])
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_aspect("equal")


def legend_handles():
    return [mpatches.Patch(color=LEVEL_COLOR[lvl], label=LEVELS[lvl]) for lvl in (3, 2, 1, 0)] + [
        mpatches.Patch(facecolor="#888", alpha=1.0, label="measured hexagon"),
        mpatches.Patch(facecolor="#888", alpha=0.45,
                       label="pale = buffer, not measured (right panel)"),
        mpatches.Patch(facecolor=CITY_FILL, alpha=0.55, label="inside Albuquerque city limits")]


def overview_figure(plan, points, city, roads, grid):
    # Fixed extent, so a session far outside the city cannot zoom the map out.
    x0, y0, x1, y1 = city.total_bounds
    extent = (x0 - 1500, y0 - 1500, x1 + 1500, y1 + 1500)
    carriers = sorted(plan["carrier"].unique())
    fig, axes = plt.subplots(len(carriers), 2, figsize=(9, 4.6 * len(carriers)), squeeze=False)
    for i, c in enumerate(carriers):
        p = plan[plan["carrier"] == c]
        for j, (col, title) in enumerate((("claimed", f"{c}: FCC claims"),
                                          ("measured", f"{c}: we measured"))):
            ax = axes[i][j]
            frame(ax, city, roads, extent)
            draw(ax, p, col, grid)
            # Hexagons are ~350 m across, invisible at city scale: ring each site too.
            points[points["carrier"] == c].plot(ax=ax, facecolor="none", edgecolor=INK,
                                                markersize=140, linewidth=1.2)
            ax.set_title(title, loc="left", fontsize=10, color=INK)
    fig.legend(handles=legend_handles(), loc="lower center", ncol=4, frameon=False, fontsize=8)
    fig.suptitle("Albuquerque: FCC-claimed vs. measured tier (only places we measured)",
                 x=0.02, ha="left", fontsize=11, color=INK)
    fig.tight_layout(rect=[0, 0.55 / fig.get_figheight(), 1, 0.96])   # ~0.55 in for the legend
    return fig


def site_figure(plan, own, sess, points, city, roads, grid):
    """One row per carrier and measured hexagon; repeat visits share a row (median)."""
    sites = (own.dropna(subset=["own_hex"])
             .merge(sess[["session_id", "download", "upload", "technology"]], on="session_id")
             .groupby(["carrier", "own_hex"])
             .agg(sessions=("session_id", "size"), download=("download", "median"),
                  upload=("upload", "median"),
                  technology=("technology", lambda t: "/".join(sorted(set(t.astype(str))))))
             .reset_index()
             .merge(grid[["h3_res9_id", "centroid"]], left_on="own_hex", right_on="h3_res9_id"))
    if sites.empty:
        return None

    fig, axes = plt.subplots(len(sites), 2, figsize=(8, 4 * len(sites)), squeeze=False)
    for i, r in sites.iterrows():
        cx, cy = r["centroid"].x, r["centroid"].y
        ext = (cx - ZOOM_M, cy - ZOOM_M, cx + ZOOM_M, cy + ZOOM_M)
        p = plan[plan["carrier"] == r["carrier"]]
        pts = points[points["carrier"] == r["carrier"]].cx[ext[0]:ext[2], ext[1]:ext[3]]
        # Base grid in grey first, so unclaimed hexagons still show the shape of the area.
        base = grid.cx[ext[0]:ext[2], ext[1]:ext[3]]
        for j, (col, title) in enumerate((("claimed", "FCC claims"), ("measured", "measured"))):
            ax = axes[i][j]
            frame(ax, city, roads, ext)
            base.plot(ax=ax, color=BASE, linewidth=0.3, edgecolor="white", zorder=0)
            draw(ax, p, col, grid)
            pts.plot(ax=ax, color=INK, markersize=30, zorder=5)
            ax.set_title(f"{r['carrier']}: {title}\n{r['sessions']} session(s), median "
                         f"{fmt_mbps(r['download'])}/{fmt_mbps(r['upload'])} Mbps on "
                         f"{r['technology']}", loc="left", fontsize=8, color=INK)
    fig.legend(handles=legend_handles(), loc="lower center", ncol=4, frameon=False, fontsize=8)
    fig.tight_layout(rect=[0, 0.55 / fig.get_figheight(), 1, 1])
    return fig


def main():
    ap = argparse.ArgumentParser(description="Map FCC-claimed vs. measured tier.")
    ap.add_argument("--csv", type=Path, default=cfg.MEASUREMENTS_CSV,
                    help="measurements CSV from cellwatch_json_to_csv.py "
                         "(default: measurements/cellwatch_measurements.csv)")
    ap.add_argument("--out-dir", type=Path, default=cfg.RESULTS,
                    help="folder for figures/ and tables/ (default: results/)")
    args = ap.parse_args()
    figures, tables = args.out_dir / "figures", args.out_dir / "tables"

    sess = common.session_table(common.load_measurements(args.csv))
    claims = common.load_claims()
    city = common.load_city()
    roads_file = common.require(cfg.ROADS_FILE, "run: python scripts/download_data.py --steps census")
    roads = gpd.read_file(f"zip://{roads_file.as_posix()}").to_crs(cfg.UTM13N)
    roads = roads[roads["MTFCC"].isin(["S1100", "S1200"])]     # primary and secondary roads

    plan, grid, own, points = build_plan(sess, claims)
    if plan.empty:
        raise SystemExit("No session has both a download and an upload result; nothing to map.")
    print(f"{len(plan)} hexagons shown ({int(plan['is_measured'].sum())} measured, "
          f"{int((~plan['is_measured']).sum())} buffer) for {plan['carrier'].nunique()} carrier(s)")
    outside = int(own["own_hex"].isna().sum())
    if outside:
        print(f"{outside} session(s) fall outside the FCC hexagon grid (beyond the "
              "Albuquerque bounding box) and are not mapped.")

    common.save_figure(overview_figure(plan, points, city, roads, grid),
                       figures / "map_overview.png")
    fig = site_figure(plan, own, sess, points, city, roads, grid)
    if fig is not None:
        common.save_figure(fig, figures / "map_sites.png")

    gap = (plan[plan["is_measured"]].assign(gap=lambda d: d["measured"] - d["claimed"])
           [["carrier", "h3_res9_id", "claimed", "measured", "gap"]])
    print("\nMeasured level minus claimed level, measured hexagons only "
          "(negative = the map promised more than we got):")
    print(gap.to_string(index=False))
    common.save_table(gap, tables / "claimed_vs_measured.csv")


if __name__ == "__main__":
    main()
