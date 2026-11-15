#!/usr/bin/env python3
"""What the FCC map claims for Albuquerque, and where to measure.

    python scripts/analyze_coverage.py [--out-dir results]

Reads the FCC hexagons, the city boundary and the Ookla block-group averages made by
download_data.py. Writes:

  tables/fcc_environment_check.csv  hexagons per carrier, tier and environment code
  tables/fcc_coverage.csv           share of the city each carrier claims, per tier
  tables/ookla_by_claims.csv        Ookla speed by how many carriers claim 35/3
  tables/candidate_sites.csv        measurement sites, stratified by carrier agreement
  figures/fcc_coverage_by_tier.png  claimed coverage by carrier and tier
  figures/fcc_coverage_maps.png     where each carrier claims each tier
  figures/fcc_agreement_35_3.png    how many carriers claim 35/3 in each hexagon
  figures/ookla_vs_claims.png       Ookla download speed vs. carriers claiming 35/3

How to read the FCC data. One row is one H3 resolution-9 hexagon (about 0.1 km^2), one
carrier and one speed tier. The hexagons are the carriers' modelled coverage, not
measurements. All carriers share the same hexagon grid, so carriers can be compared by
joining on h3_res9_id. Columns: mindown / minup = claimed minimum download / upload
Mbps; minsignal = signal strength (dBm) the model assumed; technology = 400 (4G LTE)
or 500 (5G-NR); environmnt = 0 for outdoor stationary only, 1 for outdoor stationary
AND in-vehicle. Because environmnt is cumulative, outdoor-stationary coverage is every
row; in-vehicle coverage is only the environmnt == 1 rows.
"""
import argparse
from pathlib import Path

import geopandas as gpd
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.ticker import FuncFormatter

import common
import config as cfg
from common import GRID, INK, INK_MUTED

CARRIERS = cfg.CARRIERS
# Carrier colours (checked for colour-vision deficiency) and a light-to-dark ramp for
# the number of carriers that agree.
CARRIER_COLOR = {"Verizon": "#2a78d6", "T-Mobile": "#eb6834", "AT&T": "#1baf7a"}
RAMP = {1: "#c6dbef", 2: "#6aaed6", 3: "#1f5c9e"}

# Candidate sites: (carriers claiming 35/3, sites to draw) and the random seed.
SITE_QUOTA = [(3, 8), (2, 6), (1, 6)]
SEED = 585

plt.rcParams.update({
    "figure.dpi": 120, "font.size": 9,
    "axes.edgecolor": GRID, "axes.labelcolor": INK_MUTED,
    "xtick.color": INK_MUTED, "ytick.color": INK_MUTED,
    "axes.spines.top": False, "axes.spines.right": False,
})


def blank_axes(ax):
    ax.set_xticks([])
    ax.set_yticks([])
    for s in ax.spines.values():
        s.set_visible(False)


def environment_check(hexes):
    """Check the spec's reading of `environmnt` against the data: stationary-only
    hexagons (0) should have weaker assumed signal and lie farther out than 1."""
    rows = []
    for (carrier, tier), g in hexes.items():
        centre = g.union_all().centroid
        for env, sub in g.groupby("environmnt"):
            rows.append({
                "carrier": carrier, "tier": tier, "environmnt": env,
                "hexagons": len(sub),
                "mean_signal_dBm": round(sub["minsignal"].mean(), 1),
                "mean_km_from_centre": round(sub.geometry.centroid.distance(centre).mean() / 1000, 1),
            })
    return pd.DataFrame(rows).sort_values(["carrier", "tier", "environmnt"])


def coverage_summary(hexes, city_shape):
    """Share of the city each carrier claims per tier. The files cover a bounding box
    about 4x the city, so hexagons are clipped to the city limits first."""
    city_km2 = city_shape.area / 1e6
    clipped, rows = {}, []
    for (carrier, tier), g in hexes.items():
        inside = gpd.clip(g, city_shape)
        clipped[(carrier, tier)] = inside
        rows.append({
            "carrier": carrier, "tier": tier,
            "hex_in_bbox": len(g),
            "km2_in_city": round(inside.geometry.area.sum() / 1e6, 1),
            "in_vehicle_pct": round(100 * (g["environmnt"] == 1).mean(), 1),
        })
    cov = pd.DataFrame(rows)
    cov["pct_of_city"] = (100 * cov["km2_in_city"] / city_km2).round(1)
    cov["tier"] = pd.Categorical(cov["tier"], cfg.TIERS, ordered=True)
    return cov.sort_values(["tier", "carrier"]).reset_index(drop=True), clipped, city_km2


def pct(cov, carrier, tier):
    return cov[(cov.carrier == carrier) & (cov.tier == tier)]["pct_of_city"].iloc[0]


def chart_coverage_bars(cov):
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    x = range(len(cfg.TIERS))
    w = 0.26
    for i, c in enumerate(CARRIERS):
        vals = [pct(cov, c, t) for t in cfg.TIERS]
        pos = [xi + (i - 1) * w for xi in x]
        bars = ax.bar(pos, vals, width=w * 0.92, color=CARRIER_COLOR[c], label=c,
                      edgecolor="white", linewidth=1.4)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.0f}%",
                    ha="center", va="bottom", fontsize=8, color=INK)
    ax.set_xticks(list(x))
    ax.set_xticklabels(cfg.TIERS)
    ax.set_ylabel("Share of Albuquerque claimed covered")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.set_ylim(0, 118)
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.legend(frameon=False, ncol=3, loc="upper center", bbox_to_anchor=(0.5, 1.16))
    ax.set_title("FCC-claimed mobile coverage, outdoor stationary", loc="left",
                 color=INK, fontsize=10.5, pad=24)
    fig.tight_layout()
    return fig


def chart_coverage_maps(clipped, cov, city_wgs):
    """One row per carrier, one column per tier, same extent in every panel."""
    minx, miny, maxx, maxy = city_wgs.total_bounds
    pad = 0.02
    fig, axes = plt.subplots(3, 3, figsize=(8.4, 8.0))
    for r, c in enumerate(CARRIERS):
        for col, t in enumerate(cfg.TIERS):
            ax = axes[r][col]
            clipped[(c, t)].to_crs("EPSG:4326").plot(ax=ax, color=CARRIER_COLOR[c],
                                                     linewidth=0, alpha=0.85)
            city_wgs.boundary.plot(ax=ax, color=INK, linewidth=0.7)
            ax.set_xlim(minx - pad, maxx + pad)
            ax.set_ylim(miny - pad, maxy + pad)
            blank_axes(ax)
            ax.set_title(f"{pct(cov, c, t):.0f}% of city", fontsize=8, color=INK_MUTED, pad=2)
            if r == 0:
                ax.text(0.5, 1.22, t, transform=ax.transAxes, ha="center", fontsize=10,
                        color=INK)
            if col == 0:
                ax.text(-0.08, 0.5, c, transform=ax.transAxes, rotation=90,
                        va="center", ha="center", fontsize=10, color=INK)
    fig.suptitle("FCC-claimed coverage footprint, Albuquerque (outdoor stationary)",
                 x=0.02, ha="left", fontsize=11, color=INK)
    fig.tight_layout(rect=[0.02, 0, 1, 0.95])
    return fig


def carrier_agreement(clipped, city_shape):
    """How many carriers claim 5G-NR 35/3 in each hexagon inside the city. All carriers
    share the H3 grid, so this is a join on h3_res9_id."""
    sets, geoms = {}, {}
    for c in CARRIERS:
        g = clipped[(c, "5G-NR 35/3")]
        keep = g[g.geometry.centroid.within(city_shape)].to_crs("EPSG:4326")
        sets[c] = set(keep["h3_res9_id"])
        for hid, geom in zip(keep["h3_res9_id"], keep.geometry):
            geoms.setdefault(hid, geom)    # shared grid: any carrier supplies the shape
    agree = pd.DataFrame({"h3_res9_id": sorted(set().union(*sets.values()))})
    for c in CARRIERS:
        agree[c] = agree["h3_res9_id"].isin(sets[c])
    agree["n_carriers"] = agree[CARRIERS].sum(axis=1)
    return gpd.GeoDataFrame(agree, geometry=[geoms[h] for h in agree["h3_res9_id"]],
                            crs="EPSG:4326")


def chart_agreement(agree, counts, city_wgs):
    fig, ax = plt.subplots(figsize=(6.4, 6.4))
    for n in (1, 2, 3):
        sub = agree[agree["n_carriers"] == n]
        if len(sub):
            sub.plot(ax=ax, color=RAMP[n], linewidth=0)
    city_wgs.boundary.plot(ax=ax, color=INK, linewidth=0.8)
    blank_axes(ax)
    handles = [mpatches.Patch(color=RAMP[n], label=f"{n} carrier{'s' if n > 1 else ''}"
                              f"  ({counts.get(n, 0):,})") for n in (1, 2, 3)]
    ax.legend(handles=handles, frameon=False, loc="lower left", title="Claim 35/3 Mbps")
    ax.set_title("Carrier agreement on 5G-NR 35/3 coverage", loc="left", fontsize=11,
                 color=INK)
    fig.tight_layout()
    return fig


def ookla_by_claims(clipped):
    """Ookla speed per block group against how many carriers claim 35/3 there.

    Indicative only: Ookla pools all carriers, its tests are self-selected, and
    carriers claim 35/3 where the network was already good, so this cannot test any
    one carrier's claim. Our own per-carrier measurements can.
    """
    quarter = cfg.OOKLA_QUARTERS[0]
    path = common.require(cfg.PROCESSED / f"abq_bg_ookla_{quarter}.geojson",
                          "run: python scripts/download_data.py --steps ookla")
    bgs = gpd.read_file(path).to_crs(cfg.UTM13N)
    bgs = bgs[bgs["dl_mbps"].notna()].copy()
    bgs["bg_area"] = bgs.geometry.area

    # Fraction of each block group's area that each carrier claims at 35/3. Summed
    # across carriers: the expected number of carriers claiming 35/3 there (0 to 3).
    for c in CARRIERS:
        g = clipped[(c, "5G-NR 35/3")][["geometry"]]
        inter = gpd.overlay(bgs[["GEOID", "geometry"]], g, how="intersection",
                            keep_geom_type=True)
        frac = inter.assign(a=inter.geometry.area).groupby("GEOID")["a"].sum()
        bgs[c] = (bgs["GEOID"].map(frac).fillna(0) / bgs["bg_area"]).clip(0, 1)
    bgs["n_claim"] = bgs[CARRIERS].sum(axis=1)
    bands = ["under 1", "1 to 2", "2 to 3"]
    bgs["band"] = pd.cut(bgs["n_claim"], [-0.01, 1, 2, 3.01], labels=bands)

    summary = bgs.groupby("band", observed=True).agg(
        block_groups=("GEOID", "size"),
        median_dl_mbps=("dl_mbps", "median"),
        median_lat_ms=("lat_ms", "median"),
        total_tests=("n_tests", "sum"),
    ).round(1)

    fig, ax = plt.subplots(figsize=(7.0, 4.0))
    present = [b for b in bands if (bgs["band"] == b).any()]
    data = [bgs.loc[bgs["band"] == b, "dl_mbps"].values for b in present]
    labels = [f"{b}\n(n={(bgs['band'] == b).sum()})" for b in present]
    bp = ax.boxplot(data, tick_labels=labels, patch_artist=True, widths=0.5,
                    medianprops=dict(color=INK, linewidth=2),
                    flierprops=dict(marker="o", markersize=3, markerfacecolor=GRID,
                                    markeredgecolor="none"))
    for patch, shade in zip(bp["boxes"], [RAMP[1], RAMP[2], RAMP[3]]):
        patch.set_facecolor(shade)
        patch.set_edgecolor("white")
        patch.set_linewidth(1.4)
    ax.axhline(35, color="#e34948", linewidth=1.5, linestyle="--")
    ax.text(0.55, 48, "the 35 Mbps claim", va="bottom", ha="left", fontsize=8,
            color="#e34948")
    for i, b in enumerate(present, start=1):
        med = bgs.loc[bgs["band"] == b, "dl_mbps"].median()
        ax.annotate(f"{med:.0f} Mbps", xy=(i + 0.26, med), xytext=(i + 0.34, med),
                    va="center", ha="left", fontsize=8, color=INK,
                    arrowprops=dict(arrowstyle="-", color=GRID, linewidth=0.8))
    ax.set_xlim(0.4, len(present) + 0.75)
    ax.set_ylabel(f"Ookla median download (Mbps), {quarter}")
    ax.set_xlabel("Carriers claiming 35/3 in the block group (area-weighted)")
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.set_title("Measured speed rises with the number of carriers claiming coverage",
                 loc="left", fontsize=10.5, color=INK, pad=10)
    fig.tight_layout()
    return bgs, summary, fig


def candidate_sites(agree, city_shape):
    """Stratified sample of hexagons to measure: where all three carriers claim 35/3
    (a miss there is the strongest finding), where two do (one carrier's claim against
    another's), and where only one does (the edge of a single carrier's model)."""
    pts = agree.to_crs(cfg.UTM13N)
    cent = pts.to_crs("EPSG:4326").geometry
    pts["lon"] = [g.centroid.x for g in cent]
    pts["lat"] = [g.centroid.y for g in cent]
    pts = pts[pts.geometry.centroid.within(city_shape)]

    picks = []
    for n, k in SITE_QUOTA:
        sub = pts[pts["n_carriers"] == n]
        if len(sub):
            picks.append(sub.sample(min(k, len(sub)), random_state=SEED))
    sites = pd.concat(picks).sort_values("n_carriers", ascending=False).reset_index(drop=True)
    sites["claimed_by"] = sites[CARRIERS].apply(
        lambda r: ", ".join(c for c in CARRIERS if r[c]), axis=1)
    return sites[["h3_res9_id", "n_carriers", "claimed_by", "lat", "lon"]]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out-dir", type=Path, default=cfg.RESULTS,
                    help="folder for tables/ and figures/ (default: results/)")
    args = ap.parse_args()
    tables, figures = args.out_dir / "tables", args.out_dir / "figures"

    hexes = {(common.carrier_of(f), common.tier_of(f)): gpd.read_file(f).to_crs(cfg.UTM13N)
             for f in common.claim_files()}
    city = common.load_city()
    city_shape = city.union_all()
    city_wgs = city.to_crs("EPSG:4326")

    print("== Environment codes (0 = stationary only, 1 = stationary and in-vehicle)")
    env = environment_check(hexes)
    print(env.to_string(index=False))
    print("Code 0 should have weaker assumed signal and lie farther out than code 1.\n")
    common.save_table(env, tables / "fcc_environment_check.csv")

    print("\n== Claimed coverage")
    cov, clipped, city_km2 = coverage_summary(hexes, city_shape)
    print(f"Albuquerque city area: {city_km2:,.0f} km^2\n")
    print(cov.to_string(index=False))
    print()
    print(cov.pivot(index="tier", columns="carrier", values="pct_of_city").to_string())
    common.save_table(cov, tables / "fcc_coverage.csv")
    common.save_figure(chart_coverage_bars(cov), figures / "fcc_coverage_by_tier.png")
    common.save_figure(chart_coverage_maps(clipped, cov, city_wgs),
                       figures / "fcc_coverage_maps.png")

    print("\n== Carrier agreement on 5G-NR 35/3")
    agree = carrier_agreement(clipped, city_shape)
    counts = agree["n_carriers"].value_counts().sort_index()
    for k, v in counts.items():
        print(f"  {k} carrier(s): {v:>6,}  ({100 * v / len(agree):4.1f}%)")
    common.save_figure(chart_agreement(agree, counts, city_wgs),
                       figures / "fcc_agreement_35_3.png")

    print(f"\n== Ookla ({cfg.OOKLA_QUARTERS[0]}) by number of carriers claiming 35/3")
    bgs, summary, fig = ookla_by_claims(clipped)
    print(summary.to_string())
    below = (bgs["dl_mbps"] < 35).sum()
    print(f"\n{below} of {len(bgs)} block groups with Ookla data have a median download "
          f"below 35 Mbps ({100 * below / len(bgs):.0f}%).")
    print("\nAT&T alone (the carrier whose 35/3 claim covers the least):")
    bgs["att_band"] = pd.cut(bgs["AT&T"], [-0.01, 0.1, 0.9, 1.01],
                             labels=["none (<10%)", "partial", "full (>90%)"])
    print(bgs.groupby("att_band", observed=True).agg(
        block_groups=("GEOID", "size"),
        median_dl_mbps=("dl_mbps", "median"),
        total_tests=("n_tests", "sum")).round(1).to_string())
    common.save_table(summary.reset_index(), tables / "ookla_by_claims.csv")
    common.save_figure(fig, figures / "ookla_vs_claims.png")

    print("\n== Candidate measurement sites")
    sites = candidate_sites(agree, city_shape)
    print(sites.to_string(index=False))
    print("Check each one in a map app: it must be somewhere you can stand.")
    common.save_table(sites, tables / "candidate_sites.csv")


if __name__ == "__main__":
    main()
