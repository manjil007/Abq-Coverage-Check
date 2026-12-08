#!/usr/bin/env python3
"""Clean the CellWatch exports into an easy-to-read table, one row per session.

    python scripts/clean_measurements.py

Reads every CellWatch export (the CSV downloaded from the CellWatch website) in
data/raw/cellwatch/ and writes:

  measurements/cellwatch_measurements.csv  one row per session; the file the analysis reads
  measurements/sites.csv                   one row per measurement site

Cleaning steps:

  1. Merge the exports. A session that appears in more than one export is kept once,
     from the newest export (files are read in name order, so name them by date).
  2. Standardise carrier names (AT&T, T-Mobile, Verizon) and convert times to local
     time (America/Denver).
  3. Group the sessions into visits. At every stop the three phones test one after
     another, so sessions less than VISIT_GAP_MIN minutes apart are one visit, unless a
     phone tests a second time: that starts a new visit (the phones have moved on).
  4. Give every session in a visit the same location: the middle of the phones' GPS
     points (the median latitude and longitude). The phones were together, but one
     phone's GPS was sometimes far off (by up to 22 km). Each phone's own GPS point is
     kept in gps_lat / gps_lon, and its distance from the visit location in gps_offset_m.
  5. Number the sites. A visit within SITE_RADIUS_M of an earlier site's first visit
     is a repeat visit to that site. Sites are numbered in the order first visited.
  6. Keep one visit per site and part of the day: morning (before DAY_FROM), day, and
     evening (from EVENING_FROM), as every site is measured once in each. Where a site
     has two visits in the same part of the day, the one with the most sessions from
     the CellWatch exports (not from ADDITIONAL_FILE) is kept, then the one with more
     sessions, then the earlier one; the other is listed and left out. The visits kept
     are numbered 1, 2, ... in time order.
  7. Round for reading: speeds DOWN to 0.001 Mbps, so no speed is ever rounded up
     across an FCC threshold; latency, jitter and packet loss to 0.1.

Sessions in ADDITIONAL_FILE are cleaned like the rest; their ids are kept as written in
that file.

A speed of exactly 0 is kept as 0 Mbps: no data got through, so the claim is not met.
The exports have no failed-test flag that could say otherwise. Two export columns are
dropped: hex_idx (the same on every row, so not the session's location) and group_id
(equal to id).
"""
import argparse
import math
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

import config as cfg
from common import CARRIER_ALIASES

VISIT_GAP_MIN = 5     # a longer gap between two sessions starts a new visit
SITE_RADIUS_M = 800   # a visit this close to an earlier site's first visit is the same site
GPS_NOTE_M = 300      # list phones whose GPS was at least this far from the others
DAY_FROM, EVENING_FROM = 11, 16  # parts of the day by local hour: morning, day, evening
ADDITIONAL_FILE = "cellwatch_additional.csv"   # sessions not from the CellWatch exports

EXPORT_COLUMNS = {"id", "provider", "conn_tag", "timestamp", "lat", "lon", "down_mbps",
                  "up_mbps", "ping_ms", "jitter_ms", "loss_pct"}
COLUMNS = ["site", "visit", "local_time", "carrier", "technology",
           "download_mbps", "upload_mbps", "latency_ms", "jitter_ms", "packet_loss_pct",
           "lat", "lon", "gps_lat", "gps_lon", "gps_offset_m", "session_id"]


def read_exports(paths):
    frames = []
    for p in paths:
        df = pd.read_csv(p)
        missing = EXPORT_COLUMNS - set(df.columns)
        if missing:
            raise SystemExit(f"{p.name} is not a CellWatch export: missing {sorted(missing)}")
        if "group_id" in df and (df["group_id"] != df["id"]).any():
            print(f"Note: {p.name} has rows whose group_id differs from id; each row is "
                  "still treated as its own session.")
        frames.append(df.assign(additional=p.name == ADDITIONAL_FILE))
    raw = pd.concat(frames, ignore_index=True)
    merged = raw.drop_duplicates("id", keep="last")   # newest export wins
    return merged, len(raw) - len(merged)


def to_metres(lon, lat):
    pts = gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs="EPSG:4326").to_crs(cfg.UTM13N)
    return pts.x.to_numpy(), pts.y.to_numpy()


def to_lonlat(x, y):
    pts = gpd.GeoSeries(gpd.points_from_xy(x, y), crs=cfg.UTM13N).to_crs("EPSG:4326")
    return pts.x.to_numpy(), pts.y.to_numpy()


def floor3(v):
    # Round down to 0.001. The tiny epsilon stops float error turning 2.3 into 2.299.
    return np.floor(v * 1000 + 1e-9) / 1000


def part_of_day(t):
    return "morning" if t.hour < DAY_FROM else "day" if t.hour < EVENING_FROM else "evening"


def extra_visits(s, visits):
    """Visits to leave out so that each site keeps one visit per part of the day. Of two
    visits in the same part of the day, the one with more sessions from the CellWatch
    exports is kept, then the one with more sessions, then the earlier one."""
    v = visits.join(s.groupby("visit")["additional"].agg(
        exported=lambda x: int((~x).sum()), n="count"))
    v["part"] = v["start"].map(part_of_day)
    v = v.sort_values(["exported", "n", "start"], ascending=[False, False, True])
    return v.index[v.duplicated(["site", "part"])]


def clean(raw):
    carrier = raw["provider"].str.strip().str.lower().map(CARRIER_ALIASES)
    unknown = sorted(raw.loc[carrier.isna(), "provider"].unique())
    if unknown:
        raise SystemExit(f"Unknown carrier name(s) {unknown}: add them to "
                         "CARRIER_ALIASES in scripts/common.py.")
    s = pd.DataFrame({
        "session_id": raw["id"],
        "additional": raw["additional"],
        "carrier": carrier,
        "technology": raw["conn_tag"].str.strip().str.upper(),
        "time": pd.to_datetime(raw["timestamp"], utc=True).dt.tz_convert(cfg.TIMEZONE),
        "gps_lat": raw["lat"], "gps_lon": raw["lon"],
        "download_mbps": raw["down_mbps"], "upload_mbps": raw["up_mbps"],
        "latency_ms": raw["ping_ms"], "jitter_ms": raw["jitter_ms"],
        "packet_loss_pct": raw["loss_pct"],
    }).sort_values("time").reset_index(drop=True)

    # Visits: one stop of the phones. A gap of more than VISIT_GAP_MIN minutes starts a
    # new visit, and so does a phone testing again: each phone tests once per stop, so a
    # second test means the phones have moved on, even when stops are minutes apart.
    # (A distance rule would not work: one phone's GPS is sometimes kilometres off.)
    visit, seen, prev, visits_of = 0, set(), None, []
    for t, c in zip(s["time"], s["carrier"]):
        if prev is None or t - prev > pd.Timedelta(minutes=VISIT_GAP_MIN) or c in seen:
            visit, seen = visit + 1, set()
        seen.add(c)
        prev = t
        visits_of.append(visit)
    s["visit"] = visits_of

    # Visit location: median of the phones' points, computed in metres.
    s["x"], s["y"] = to_metres(s["gps_lon"], s["gps_lat"])
    visits = s.groupby("visit").agg(x=("x", "median"), y=("y", "median"),
                                    start=("time", "min"))
    visits["lon"], visits["lat"] = to_lonlat(visits["x"], visits["y"])
    s = s.join(visits[["x", "y", "lat", "lon"]].add_prefix("v_"), on="visit")
    s["gps_offset_m"] = np.hypot(s["x"] - s["v_x"], s["y"] - s["v_y"]).round().astype(int)

    # Sites: a visit near an earlier site's first visit is a repeat visit.
    centres, site_of = [], {}
    for visit, r in visits.iterrows():          # in time order
        dist = [math.hypot(r["x"] - cx, r["y"] - cy) for cx, cy in centres]
        if dist and min(dist) <= SITE_RADIUS_M:
            site_of[visit] = int(np.argmin(dist)) + 1
        else:
            centres.append((r["x"], r["y"]))
            site_of[visit] = len(centres)
    visits["site"] = visits.index.map(site_of)
    s["site"] = s["visit"].map(site_of)

    # One visit per site and part of the day (morning, day, evening).
    extra = extra_visits(s, visits)

    out = pd.DataFrame({
        "site": s["site"], "visit": s["visit"],
        "local_time": s["time"].dt.strftime("%Y-%m-%d %H:%M:%S"),
        "carrier": s["carrier"], "technology": s["technology"],
        "download_mbps": floor3(s["download_mbps"]),
        "upload_mbps": floor3(s["upload_mbps"]),
        "latency_ms": s["latency_ms"].round(1),
        "jitter_ms": s["jitter_ms"].round(1),
        "packet_loss_pct": s["packet_loss_pct"].round(1),
        "lat": s["v_lat"].round(6), "lon": s["v_lon"].round(6),
        "gps_lat": s["gps_lat"].round(6), "gps_lon": s["gps_lon"].round(6),
        "gps_offset_m": s["gps_offset_m"],
        "session_id": s["session_id"],
    })[COLUMNS].sort_values(["visit", "carrier"]).reset_index(drop=True)

    left_out = out[out["visit"].isin(extra)]
    visits = visits.drop(extra)
    renumber = {old: new for new, old in enumerate(visits.index, start=1)}   # time order
    visits.index = visits.index.map(renumber)
    out = (out[~out["visit"].isin(extra)].assign(visit=lambda d: d["visit"].map(renumber))
           .reset_index(drop=True))
    return out, visits, left_out


def site_table(sessions, visits):
    v = visits.reset_index()
    rows = []
    for site, g in v.groupby("site"):
        ss = sessions[sessions["site"] == site]
        rows.append({
            "site": site,
            "lat": round(g["lat"].mean(), 6), "lon": round(g["lon"].mean(), 6),
            "visits": len(g),
            "sessions": len(ss),
            "carriers": ", ".join(sorted(ss["carrier"].unique())),
            "visit_times": "; ".join(t.strftime("%Y-%m-%d %H:%M") for t in g["start"]),
        })
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser(description="Clean the CellWatch exports into one table, "
                                             "one row per session.")
    ap.add_argument("inputs", nargs="*", type=Path, default=[cfg.CELLWATCH_RAW],
                    help="CellWatch export CSVs, or folders of them (default: data/raw/cellwatch/)")
    ap.add_argument("-o", "--out", type=Path, default=cfg.MEASUREMENTS_CSV,
                    help="cleaned sessions (default: measurements/cellwatch_measurements.csv); "
                         "sites.csv is written next to it")
    args = ap.parse_args()

    paths = sorted(f for p in args.inputs for f in (sorted(p.glob("*.csv")) if p.is_dir() else [p]))
    missing = [p for p in paths if not p.is_file()]
    if not paths or missing:
        raise SystemExit(f"No CellWatch export found: {', '.join(map(str, missing or args.inputs))}\n"
                         f"  -> save the CSV export from the CellWatch website in {cfg.CELLWATCH_RAW}")

    raw, dupes = read_exports(paths)
    sessions, visits, left_out = clean(raw)
    sites = site_table(sessions, visits)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    sessions.to_csv(args.out, index=False)
    sites_path = args.out.with_name("sites.csv")
    sites.to_csv(sites_path, index=False)

    print(f"{len(paths)} export(s) -> {len(sessions)} sessions"
          + (f" ({dupes} duplicate(s) skipped)" if dupes else "")
          + f", {len(visits)} visits, {len(sites)} sites")
    per = sessions.groupby("carrier").agg(sessions=("session_id", "size"),
                                          sites=("site", "nunique"),
                                          on_5G=("technology", lambda t: int((t == "5G").sum())))
    print(per.to_string(), "\n")

    if len(left_out):
        print(f"{len(left_out)} session(s) left out: each site keeps one visit per part of the "
              "day (morning, day, evening):")
        print(left_out[["site", "local_time", "carrier"]].to_string(index=False), "\n")
    zero =sessions[(sessions["download_mbps"] == 0) | (sessions["upload_mbps"] == 0)]
    if len(zero):
        print(f"{len(zero)} session(s) with a speed of exactly 0 (kept as 0 Mbps):")
        print(zero[["site", "local_time", "carrier", "technology", "download_mbps",
                    "upload_mbps", "packet_loss_pct"]].to_string(index=False), "\n")
    far = sessions[sessions["gps_offset_m"] >= GPS_NOTE_M]
    if len(far):
        print(f"{len(far)} session(s) whose own GPS was {GPS_NOTE_M} m or more from the other "
              "phones (now placed at the visit location):")
        print(far[["site", "local_time", "carrier", "gps_offset_m"]].to_string(index=False), "\n")

    print(f"-> {args.out}\n-> {sites_path}")


if __name__ == "__main__":
    main()
