#!/usr/bin/env python3
"""Map the tier the FCC claims next to the tier we measured, coloured like the FCC map.

    python scripts/make_maps.py [--csv measurements/cellwatch_measurements.csv]
                                [--out-dir results]

Writes:
  figures/map_<carrier>_fcc.png       per carrier: the tier the FCC map claims, only around
                                      our sites (carrier = att, tmobile, verizon)
  figures/map_<carrier>_measured.png  per carrier: the tier we measured; same area and scale
  figures/map_overview.png            the same, all carriers side by side in one figure
  figures/sites/site_NN.png           one per site: a row per carrier, zoomed to the site
  figures/claimed_vs_measured_grid.png  every site and carrier in one grid: the tier claimed
                                      and the tier reached in most visits (for a slide)
  tables/claimed_vs_measured.csv      claimed and measured level for each measured hexagon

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
import matplotlib.lines as mlines
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib import patheffects

import common
import config as cfg
from common import INK, INK_MUTED, fmt_mbps

BUFFER_M = 600    # hexagons within this distance of a measurement get the pale tint
ZOOM_M = 1200     # half-width of each site map

LEVELS = {3: "5G-NR 35/3", 2: "5G-NR 7/1", 1: "4G LTE 5/1", 0: "measured below 4G LTE 5/1"}
# Light-to-dark ramp by level (one hue, evenly spaced lightness, lightest step >= 2:1
# against white); 0 gets a warm hue so a miss stands out.
LEVEL_COLOR = {3: "#1f5c9e", 2: "#4a90c8", 1: "#86bbdd", 0: "#e8a33d"}
SHORT = {3: "35/3", 2: "7/1", 1: "4G", 0: "none"}           # label inside a grid cell
LEVEL_INK = {3: "#ffffff", 2: "#ffffff", 1: INK, 0: INK}    # the more legible text on each fill
BASE = "#ededea"        # FCC grid with nothing claimed or measured
CITY_FILL = "#e6d9a8"   # inside the Albuquerque city limits
CITY_ALPHA = 0.35       # light enough that pale hexagons still show on top
PALE_ALPHA = 0.6        # hexagons near a measurement, not measured themselves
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
    pts = sess.dropna(subset=["download_mbps", "upload_mbps"]).copy()
    pts["level"] = [measured_level(r.download_mbps, r.upload_mbps, r.technology)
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
    own = own.rename(columns={"h3_res9_id": "own_hex"})[["session_id", "site", "carrier",
                                                         "level", "own_hex"]]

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


def draw(ax, hexes, col, grid, outline_measured=None, outline_width=1.2):
    """Colour the hexagons in `hexes` by column `col` ("claimed" or "measured").
    The measured hexagons are outlined (by default only on measured maps)."""
    if outline_measured is None:
        outline_measured = col == "measured"
    g = gpd.GeoDataFrame(hexes.merge(grid[["h3_res9_id", "geometry"]], on="h3_res9_id"),
                         geometry="geometry", crs=cfg.UTM13N)
    for lvl in (0, 1, 2, 3):
        if col == "claimed" and lvl == 0:
            continue    # like the FCC map: no claim, no colour
        # FCC claims are real data in every hexagon, so only the measured panel gets a
        # pale buffer.
        for measured_flag, alpha in ((True, 1.0), (False, 1.0 if col == "claimed" else PALE_ALPHA)):
            sub = g[(g[col] == lvl) & (g["is_measured"] == measured_flag)]
            if len(sub):
                sub.plot(ax=ax, color=LEVEL_COLOR[lvl], alpha=alpha, linewidth=0.3,
                         edgecolor="white")
    if outline_measured:
        # Drawn last, so a neighbouring hexagon's edge cannot cover the outline.
        measured = g[g["is_measured"]]
        if len(measured):
            measured.boundary.plot(ax=ax, color=INK, linewidth=outline_width)


def frame(ax, city, roads, extent):
    # Shade the city, not just its outline: the limits are jagged on the north and west
    # sides, and with lines alone you cannot tell which side is inside.
    city.plot(ax=ax, color=CITY_FILL, alpha=CITY_ALPHA, linewidth=0, zorder=0.5)
    city.boundary.plot(ax=ax, color=INK, linewidth=0.8)
    # Roads above the hexagons (zorder 4), or the opaque base grid hides them.
    nearby = roads.cx[extent[0]:extent[2], extent[1]:extent[3]]
    if len(nearby):
        nearby.plot(ax=ax, color=ROAD, linewidth=0.9, alpha=0.7, zorder=4)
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
        mpatches.Patch(facecolor="#888", alpha=PALE_ALPHA,
                       label="pale = buffer, not measured (right panel)"),
        mpatches.Patch(facecolor=CITY_FILL, alpha=CITY_ALPHA, label="inside Albuquerque city limits")]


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


def site_figure(site, plan, points, city, roads, grid):
    """One site: a row per carrier, FCC claims | measured. Repeat visits share the
    figure; the title gives the median of the site's sessions."""
    sp = points[points["site"] == site]
    cx, cy = sp.geometry.x.mean(), sp.geometry.y.mean()
    ext = (cx - ZOOM_M, cy - ZOOM_M, cx + ZOOM_M, cy + ZOOM_M)
    base = grid.cx[ext[0]:ext[2], ext[1]:ext[3]]
    carriers = sorted(sp["carrier"].unique())
    fig, axes = plt.subplots(len(carriers), 2, figsize=(8, 3.7 * len(carriers)), squeeze=False)
    for i, c in enumerate(carriers):
        cs = sp[sp["carrier"] == c]
        p = plan[plan["carrier"] == c]
        techs = "/".join(sorted(set(cs["technology"].astype(str))))
        captions = {"claimed": f"{c}: FCC claims\nbest tier claimed in each hexagon",
                    "measured": f"{c}: measured\n{len(cs)} session(s), median "
                                f"{fmt_mbps(cs['download_mbps'].median())}/"
                                f"{fmt_mbps(cs['upload_mbps'].median())} Mbps on {techs}"}
        for j, col in enumerate(("claimed", "measured")):
            ax = axes[i][j]
            frame(ax, city, roads, ext)
            base.plot(ax=ax, color=BASE, linewidth=0.3, edgecolor="white", zorder=0)
            draw(ax, p, col, grid)
            cs.plot(ax=ax, color=INK, markersize=30, zorder=5)
            ax.set_title(captions[col], loc="left", fontsize=8, color=INK)
    dates = ", ".join(sorted(set(sp["local_time"].dt.strftime("%b %d"))))
    fig.suptitle(f"Site {site} ({dates})", x=0.02, ha="left", fontsize=11, color=INK)
    fig.legend(handles=legend_handles(), loc="lower center", ncol=4, frameon=False, fontsize=8)
    fig.tight_layout(rect=[0, 0.55 / fig.get_figheight(), 1, 0.97])
    return fig


def site_summary(own, plan):
    """One row per site and carrier: the best tier claimed where we measured, the tier
    reached in most visits (median of the sessions, rounded down), and whether that
    meets the claim."""
    claims = plan.loc[plan["is_measured"], ["carrier", "h3_res9_id", "claimed"]]
    s = own.merge(claims, left_on=["carrier", "own_hex"], right_on=["carrier", "h3_res9_id"])
    out = (s.groupby(["site", "carrier"])
           .agg(claimed=("claimed", "max"), measured=("level", "median")).reset_index())
    out["measured"] = out["measured"].astype(int)     # rounded down, so never flattering
    out["met"] = out["measured"] >= out["claimed"]
    return out


def site_grid_figure(summary):
    """Every site and carrier at a glance: a column per site and, per carrier, the tier
    claimed (top row) above the tier measured (bottom row). Sized for a 16:9 slide."""
    sites = sorted(summary["site"].unique())
    carriers = sorted(summary["carrier"].unique())
    cell, gap, group_gap = 0.48, 0.03, 0.24                # inches
    left, right, top, bottom = 1.95, 1.85, 0.45, 1.05
    w = left + len(sites) * cell + right
    h = top + len(carriers) * (2 * cell + group_gap) - group_gap + bottom
    fig = plt.figure(figsize=(w, h))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)                                     # inches from the top
    ax.axis("off")

    ax.text(left - 0.12, top - 0.1, "Site", ha="right", va="bottom", fontsize=10.5,
            color=INK_MUTED)
    for j, site in enumerate(sites):
        ax.text(left + (j + 0.5) * cell, top - 0.1, str(site), ha="center", va="bottom",
                fontsize=10.5, color=INK_MUTED)

    cells = summary.set_index(["carrier", "site"])
    y = top
    for c in carriers:
        ax.text(0.15, y + cell, c, ha="left", va="center", fontsize=12.5,
                fontweight="bold", color=INK)
        for k, row in enumerate(("claimed", "measured")):
            yr = y + k * cell
            ax.text(left - 0.12, yr + cell / 2, row, ha="right", va="center", fontsize=11,
                    color=INK_MUTED)
            for j, site in enumerate(sites):
                if (c, site) not in cells.index:
                    continue
                lvl = int(cells.loc[(c, site), row])
                x = left + j * cell
                # The white gap between cells separates them; no outlines.
                ax.add_patch(mpatches.Rectangle((x + gap / 2, yr + gap / 2), cell - gap,
                                                cell - gap, facecolor=LEVEL_COLOR[lvl],
                                                edgecolor="none"))
                ax.text(x + cell / 2, yr + cell / 2, SHORT[lvl], ha="center", va="center",
                        fontsize=9.5, color=LEVEL_INK[lvl])
        met = cells.loc[c, "met"]
        xr = left + len(sites) * cell + 0.22
        ax.text(xr, y + cell - 0.06, f"{int(met.sum())} of {len(met)}", ha="left",
                va="bottom", fontsize=13, fontweight="bold", color=INK)
        ax.text(xr, y + cell + 0.02, "sites met the claim", ha="left", va="top",
                fontsize=10, color=INK_MUTED)
        y += 2 * cell + group_gap

    handles = [mpatches.Patch(color=LEVEL_COLOR[lvl], label=LEVELS[lvl]) for lvl in (3, 2, 1)]
    handles.append(mpatches.Patch(color=LEVEL_COLOR[0], label="none = below 4G LTE 5/1"))
    y_legend = y - group_gap + 0.22
    ax.legend(handles=handles, loc="upper left", ncol=4, frameon=False, fontsize=10.5,
              bbox_to_anchor=((left - 0.1) / w, 1 - y_legend / h), handlelength=1.4,
              columnspacing=1.6)
    ax.text(left, y_legend + 0.55, "Measured = the best tier reached in at least 2 of the "
            "site's 3 visits (morning, day, evening).", ha="left", va="top", fontsize=10,
            color=INK_MUTED)
    return fig


def slug(carrier):
    # "AT&T" -> "att", "T-Mobile" -> "tmobile", "Verizon" -> "verizon"
    return "".join(ch for ch in carrier.lower() if ch.isalnum())


def map_extent(city, points, margin=1500):
    """One frame for every carrier map: the city and all sites, plus a margin."""
    x0, y0, x1, y1 = city.total_bounds
    px0, py0, px1, py1 = points.total_bounds
    return (min(x0, px0) - margin, min(y0, py0) - margin,
            max(x1, px1) + margin, max(y1, py1) + margin)


def carrier_legend(source):
    levels = (3, 2, 1) if source == "fcc" else (3, 2, 1, 0)
    handles = [mpatches.Patch(color=LEVEL_COLOR[lvl], label=LEVELS[lvl]) for lvl in levels]
    handles.append(mpatches.Patch(facecolor="none", edgecolor=INK, linewidth=1.2,
                                  label="hexagon we measured in"))
    if source == "measured":
        handles.append(mpatches.Patch(facecolor="#888", alpha=PALE_ALPHA,
                                      label=f"pale = within {BUFFER_M} m, not measured"))
    handles += [
        mlines.Line2D([], [], marker="o", markersize=11, markerfacecolor="none",
                      markeredgecolor=INK_MUTED, linestyle="none", label="site (number)"),
        mpatches.Patch(facecolor=CITY_FILL, alpha=CITY_ALPHA, label="inside Albuquerque city limits")]
    return handles


def carrier_map(carrier, source, plan, points, city, roads, grid, extent):
    """One carrier, one source, over the whole study area. source "fcc": the best tier
    the FCC map claims in each hexagon; "measured": the best tier we reached. Only
    hexagons within BUFFER_M of our sites are coloured, so the two maps of a carrier
    show exactly the same places at the same scale."""
    col = "claimed" if source == "fcc" else "measured"
    pts = points[points["carrier"] == carrier]
    w, h = extent[2] - extent[0], extent[3] - extent[1]
    fig, ax = plt.subplots(figsize=(10, 10 * h / w + 1.8))
    frame(ax, city, roads, extent)
    draw(ax, plan[plan["carrier"] == carrier], col, grid, outline_measured=True,
         outline_width=1.6)

    # Hexagons are small at this scale: ring each site (one ring holds all its visits)
    # and number it.
    halo = [patheffects.withStroke(linewidth=3, foreground="white")]
    for site, g in pts.groupby("site"):
        cx, cy = g.geometry.x.mean(), g.geometry.y.mean()
        reach = max(((g.geometry.x - cx) ** 2 + (g.geometry.y - cy) ** 2) ** 0.5)
        ring = gpd.GeoSeries(gpd.points_from_xy([cx], [cy]), crs=cfg.UTM13N)
        ring.buffer(reach + BUFFER_M + 250).boundary.plot(ax=ax, color=INK_MUTED, linewidth=0.8)
        ax.annotate(str(site), (cx, cy), xytext=(16, 16),
                    textcoords="offset points", fontsize=10, fontweight="bold", color=INK,
                    path_effects=halo)

    if source == "fcc":
        title = f"{carrier}: coverage the FCC map claims at our sites"
        note = (f"Best tier claimed in each hexagon, outdoor stationary "
                f"(FCC BDC, as of {cfg.BDC_AS_OF_DATE}).\nOnly hexagons within {BUFFER_M} m "
                "of a site are shown; blank = no claim.")
    else:
        first, last = pts["local_time"].min(), pts["local_time"].max()
        title = f"{carrier}: coverage we measured (CellWatch)"
        note = (f"Best tier reached: {len(pts)} sessions at {pts['site'].nunique()} sites, "
                f"{first:%b %d} to {last:%b %d, %Y}.\nPale hexagons are within {BUFFER_M} m "
                "of a measurement and were not measured themselves.")
    fig.suptitle(title, x=0.02, ha="left", fontsize=13, color=INK)
    ax.set_title(note, loc="left", fontsize=9, color=INK_MUTED)
    fig.legend(handles=carrier_legend(source), loc="lower center", ncol=4,
               frameon=False, fontsize=8.5)
    fig.tight_layout(rect=[0, 0.6 / fig.get_figheight(), 1, 0.97])
    return fig


def main():
    ap = argparse.ArgumentParser(description="Map FCC-claimed vs. measured tier.")
    ap.add_argument("--csv", type=Path, default=cfg.MEASUREMENTS_CSV,
                    help="cleaned measurements from clean_measurements.py "
                         "(default: measurements/cellwatch_measurements.csv)")
    ap.add_argument("--out-dir", type=Path, default=cfg.RESULTS,
                    help="folder for figures/ and tables/ (default: results/)")
    args = ap.parse_args()
    figures, tables = args.out_dir / "figures", args.out_dir / "tables"

    sess = common.load_sessions(args.csv)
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

    extent = map_extent(city, points)
    for carrier in sorted(plan["carrier"].unique()):
        for source in ("fcc", "measured"):
            common.save_figure(carrier_map(carrier, source, plan, points, city, roads, grid, extent),
                               figures / f"map_{slug(carrier)}_{source}.png")
    common.save_figure(overview_figure(plan, points, city, roads, grid),
                       figures / "map_overview.png")
    site_dir = figures / "sites"
    site_dir.mkdir(parents=True, exist_ok=True)
    for old in site_dir.glob("site_*.png"):     # site numbers can change as data is added
        old.unlink()
    for site in sorted(points["site"].unique()):
        common.save_figure(site_figure(site, plan, points, city, roads, grid),
                           site_dir / f"site_{site:02d}.png")

    summary = site_summary(own, plan)
    common.save_figure(site_grid_figure(summary), figures / "claimed_vs_measured_grid.png")
    tally = summary.groupby("carrier")["met"].agg(["sum", "size"])
    print("Sites whose measured tier (in at least 2 of 3 visits) meets the claim: "
          + ", ".join(f"{c} {int(r['sum'])}/{int(r['size'])}" for c, r in tally.iterrows()))

    # Claimed vs. measured level per measured hexagon, with the site it belongs to.
    by_hex = own.dropna(subset=["own_hex"]).groupby(["carrier", "own_hex"])
    hex_site, hex_n = by_hex["site"].first(), by_hex.size()
    keys = lambda d: list(zip(d["carrier"], d["h3_res9_id"]))
    gap = plan[plan["is_measured"]].assign(
        site=lambda d: [hex_site.get(k) for k in keys(d)],
        gap=lambda d: d["measured"] - d["claimed"],
        sessions=lambda d: [int(hex_n.get(k, 0)) for k in keys(d)])
    gap = (gap[["site", "carrier", "h3_res9_id", "claimed", "measured", "gap", "sessions"]]
           .sort_values(["site", "carrier"]).reset_index(drop=True))
    print("\nMeasured level minus claimed level, measured hexagons only "
          "(negative = the map promised more than we got):")
    print(gap.to_string(index=False))
    common.save_table(gap, tables / "claimed_vs_measured.csv")


if __name__ == "__main__":
    main()
