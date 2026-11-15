#!/usr/bin/env python3
"""Score our CellWatch measurements against the FCC claim at the same spot, with
Ookla as context.

    python scripts/compare_measurements.py [--csv measurements/cellwatch_measurements.csv]
                                           [--out-dir results]

An FCC mobile claim is a minimum (download, upload) speed for one carrier and tier in
one hexagon: 4G LTE 5/1, 5G-NR 7/1 or 5G-NR 35/3 Mbps. For every tier the measured
carrier claims at a test's location, we report:

  margin_mbps  measured minus the claimed minimum. This is the headline number.
  ratio        measured / claimed minimum
  speed_ok     measured >= claimed minimum
  tech_ok      the phone was on the claimed technology or better. A fast 4G result
               inside a 5G claim does not meet the 5G claim, since the claim is 5G service.
  meets_claim  speed_ok and tech_ok

A session meets a tier only if its download AND upload both meet it, because the claim
is the pair. Stationary tests are scored against every claimed hexagon; in-vehicle tests
only against hexagons with environmnt == 1. Latency has no FCC claim and is compared
with Ookla only.

Ookla tiles pool all carriers, so they say whether a result is typical for the spot,
not whether a carrier's claim holds. Each session is compared with the test-weighted
average of the Ookla tiles whose centre is within NEIGHBOURHOOD_M.

Writes to <out-dir>/tables/: tests_vs_fcc.csv (one row per speed test and claimed tier),
sessions_vs_fcc.csv (one row per session and tier) and sessions_vs_ookla.csv (one row
per session and Ookla quarter).
"""
import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd

import common
import config as cfg
from common import fmt_mbps, fmt_signed

NEIGHBOURHOOD_M = 1000   # Ookla tiles with a centre this close count as "nearby"
NAN = float("nan")


def score_tests(meas, claims):
    """Each speed test against every tier its carrier claims at the test's location.
    Returns (scored tests, tests where the carrier claims nothing)."""
    speed = meas[meas["test"].isin(["download", "upload"])].copy()
    speed["_row"] = range(len(speed))

    hit = gpd.sjoin(speed, claims.rename(columns={"carrier": "claim_carrier"}),
                    how="left", predicate="within")
    hit = hit[hit["claim_carrier"].isna() | (hit["claim_carrier"] == hit["carrier"])]
    # In-vehicle tests only count against hexagons that claim in-vehicle service.
    hit = hit[hit["environmnt"].isna() | ~hit["in_vehicle"] | (hit["environmnt"] == 1)]

    unclaimed = speed[~speed["_row"].isin(hit.loc[hit["tier"].notna(), "_row"])]

    scored = hit[hit["tier"].notna()].copy()
    # A point exactly on a hexagon edge can match two; keep one row per test and tier.
    scored = scored.drop_duplicates(["_row", "tier"])
    scored["claimed_mbps"] = scored["mindown"].where(scored["test"] == "download",
                                                     scored["minup"])
    scored["margin_mbps"] = scored["value"] - scored["claimed_mbps"]
    scored["ratio"] = (scored["value"] / scored["claimed_mbps"]).round(2)
    scored["speed_ok"] = scored["value"] >= scored["claimed_mbps"]
    scored["tech_ok"] = scored["tech_rank"] >= scored["tier"].map(cfg.TIER_TECH)
    scored["meets_claim"] = scored["speed_ok"] & scored["tech_ok"]
    scored["tier"] = pd.Categorical(scored["tier"], cfg.TIERS, ordered=True)

    cols = ["session_id", "carrier", "test", "technology", "value", "unit", "tier",
            "environmnt", "minsignal", "claimed_mbps", "margin_mbps", "ratio",
            "speed_ok", "tech_ok", "meets_claim", "h3_res9_id", "lat", "lon"]
    tests = scored[cols].sort_values(["session_id", "test", "tier"]).reset_index(drop=True)
    return tests, unclaimed


def session_verdicts(tests, meas):
    """Download and upload side by side per session and tier; meets_claim only if both
    meet it."""
    key = ["session_id", "carrier", "tier"]
    cols = ["value", "claimed_mbps", "margin_mbps", "meets_claim", "technology",
            "h3_res9_id", "environmnt"]
    dl = tests[tests["test"] == "download"].set_index(key)[cols].add_prefix("dl_")
    ul = tests[tests["test"] == "upload"].set_index(key)[cols].add_prefix("ul_")

    # Outer join: a session whose upload failed, or drifted into a hexagon without this
    # tier, still shows up, with the missing half blank and meets_claim False.
    s = dl.join(ul, how="outer").reset_index()
    for c in ("technology", "h3_res9_id", "environmnt"):
        s[f"dl_{c}"] = s[f"dl_{c}"].fillna(s[f"ul_{c}"])
    s["latency_ms"] = s["session_id"].map(
        meas[meas["test"] == "latency"].groupby("session_id")["value"].first())
    # eq(True), not astype(bool): a missing half is NaN, and bool(NaN) is True.
    s["meets_claim"] = s["dl_meets_claim"].eq(True) & s["ul_meets_claim"].eq(True)

    return s.rename(columns={
        "dl_technology": "measured_tech", "dl_value": "dl_mbps", "ul_value": "ul_mbps",
        "dl_claimed_mbps": "dl_claim", "ul_claimed_mbps": "ul_claim",
        "dl_margin_mbps": "dl_margin", "ul_margin_mbps": "ul_margin",
        "dl_h3_res9_id": "h3_res9_id", "dl_environmnt": "environmnt",
    })[["session_id", "carrier", "tier", "environmnt", "measured_tech",
        "dl_mbps", "dl_claim", "dl_margin", "ul_mbps", "ul_claim", "ul_margin",
        "latency_ms", "meets_claim", "h3_res9_id"]]


def ookla_context(sess):
    """Per session and quarter: the Ookla tile the point is in (often 1-2 tests, or
    none) and the test-weighted average of all tiles within NEIGHBOURHOOD_M (steadier,
    so the *_vs_ookla ratios use it)."""
    sess = sess.copy()
    sess["quadkey"] = [common.tile_to_quadkey(*common.lonlat_to_tile(lon, lat, 16), 16)
                       for lon, lat in zip(sess["lon"], sess["lat"])]
    sess_utm = gpd.GeoDataFrame(sess, geometry=gpd.points_from_xy(sess["lon"], sess["lat"]),
                                crs="EPSG:4326").to_crs(cfg.UTM13N)
    rows = []
    for q in cfg.OOKLA_QUARTERS:
        tiles = pd.read_parquet(common.require(
            cfg.OOKLA_DIR / f"ookla_mobile_abq_{q}.parquet",
            "run: python scripts/download_data.py --steps ookla"))
        tiles_utm = gpd.GeoDataFrame(
            tiles, geometry=gpd.points_from_xy(tiles["lon_center"], tiles["lat_center"]),
            crs="EPSG:4326").to_crs(cfg.UTM13N)
        by_qk = tiles.set_index("quadkey")

        for _, s in sess_utm.iterrows():
            tile = by_qk.loc[s["quadkey"]] if s["quadkey"] in by_qk.index else None
            near = tiles_utm[tiles_utm.distance(s.geometry) <= NEIGHBOURHOOD_M]
            w = near["tests"].sum()
            rows.append({
                "session_id": s["session_id"], "quarter": q,
                "tile_dl_mbps": NAN if tile is None else round(tile["avg_d_mbps"], 1),
                "tile_ul_mbps": NAN if tile is None else round(tile["avg_u_mbps"], 1),
                "tile_lat_ms": NAN if tile is None else tile["avg_lat_ms"],
                "tile_tests": 0 if tile is None else int(tile["tests"]),
                # Test-weighted: a tile with one test must not count as much as one with forty.
                "nbhd_dl_mbps": round((near["avg_d_mbps"] * near["tests"]).sum() / w, 1) if w else NAN,
                "nbhd_ul_mbps": round((near["avg_u_mbps"] * near["tests"]).sum() / w, 1) if w else NAN,
                "nbhd_lat_ms": round((near["avg_lat_ms"] * near["tests"]).sum() / w, 1) if w else NAN,
                "nbhd_tiles": len(near),
                "nbhd_tests": int(w),
            })

    out = pd.DataFrame(rows).merge(
        sess[["session_id", "carrier", "technology", "download", "upload", "latency"]],
        on="session_id")
    # Measured / Ookla: below 1 means our test was slower (for latency: faster) than
    # what Ookla users typically see nearby.
    out["dl_vs_ookla"] = (out["download"] / out["nbhd_dl_mbps"]).round(2)
    out["ul_vs_ookla"] = (out["upload"] / out["nbhd_ul_mbps"]).round(2)
    out["lat_vs_ookla"] = (out["latency"] / out["nbhd_lat_ms"]).round(2)
    return out


def print_summary(sessions, ookla):
    for sid, g in sessions.groupby("session_id"):
        s = g.iloc[0]
        print(f"Session {sid}  |  {s['carrier']}  |  phone on {s['measured_tech']}")
        print(f"  measured: {fmt_mbps(s['dl_mbps'])} down / {fmt_mbps(s['ul_mbps'])} up Mbps, "
              f"{s['latency_ms']:g} ms latency")
        for _, r in g.sort_values("tier").iterrows():
            verdict = "MEETS" if r["meets_claim"] else "DOES NOT MEET"
            why = []
            if r["dl_margin"] < 0:
                why.append(f"download {fmt_signed(r['dl_margin'])} Mbps")
            if r["ul_margin"] < 0:
                why.append(f"upload {fmt_signed(r['ul_margin'])} Mbps")
            rank = common.tech_rank(r["measured_tech"])
            if rank is not None and cfg.TIER_TECH[r["tier"]] > rank:
                why.append("phone not on 5G")
            if pd.isna(r["dl_mbps"]) or pd.isna(r["ul_mbps"]):
                why.append("download or upload missing")
            print(f"  {r['tier']:<11} {verdict:<13} "
                  f"(margin {fmt_signed(r['dl_margin'])} down, {fmt_signed(r['ul_margin'])} up)"
                  + (f"  <- {', '.join(why)}" if why else ""))
        for _, o in ookla[ookla["session_id"] == sid].iterrows():
            if o["nbhd_tests"]:
                ratios = " / ".join("n/a" if pd.isna(o[c]) else f"{o[c]}x"
                                    for c in ("dl_vs_ookla", "ul_vs_ookla", "lat_vs_ookla"))
                print(f"  Ookla {o['quarter']} within {NEIGHBOURHOOD_M} m ({o['nbhd_tests']} tests): "
                      f"{o['nbhd_dl_mbps']:g} down / {o['nbhd_ul_mbps']:g} up, {o['nbhd_lat_ms']:g} ms "
                      f"-> ours is {ratios}")
        print()


def main():
    ap = argparse.ArgumentParser(description="Score CellWatch measurements against the "
                                             "FCC claims, with Ookla as context.")
    ap.add_argument("--csv", type=Path, default=cfg.MEASUREMENTS_CSV,
                    help="measurements CSV from cellwatch_json_to_csv.py "
                         "(default: measurements/cellwatch_measurements.csv)")
    ap.add_argument("--out-dir", type=Path, default=cfg.RESULTS,
                    help="tables go in <out-dir>/tables (default: results/)")
    args = ap.parse_args()

    meas = common.load_measurements(args.csv)
    print(f"{len(meas)} tests in {meas['session_id'].nunique()} session(s), "
          f"carriers: {', '.join(sorted(meas['carrier'].unique()))}")
    claims = common.load_claims()

    tests, unclaimed = score_tests(meas, claims)
    print(f"{int(meas['test'].isin(['download', 'upload']).sum())} speed tests -> "
          f"{len(tests)} (test x claimed tier) comparisons")
    if len(unclaimed):
        print(f"{len(unclaimed)} test(s) fall where their carrier claims NO coverage:")
        print(unclaimed[["session_id", "carrier", "test", "value", "lat", "lon"]]
              .to_string(index=False))
    print()

    sessions = session_verdicts(tests, meas)
    ookla = ookla_context(common.session_table(meas))
    print_summary(sessions, ookla)

    tables = args.out_dir / "tables"
    common.save_table(tests, tables / "tests_vs_fcc.csv")
    common.save_table(sessions, tables / "sessions_vs_fcc.csv")
    common.save_table(ookla, tables / "sessions_vs_ookla.csv")


if __name__ == "__main__":
    main()
