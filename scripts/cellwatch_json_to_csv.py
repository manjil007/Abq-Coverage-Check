#!/usr/bin/env python3
"""Convert CellWatch JSON exports into the measurements CSV the analysis scripts read.

    python scripts/cellwatch_json_to_csv.py                 # every export in measurements/raw/
    python scripts/cellwatch_json_to_csv.py ellie.json emi.json -o measurements/test.csv

Standard library only. One JSON submission becomes up to three CSV rows (latency,
download, upload), each with its own timestamp, location and technology, as in the
app's Measurement History screen. Several exports are merged into one CSV; a session
that appears in more than one export (e.g. two exports from the same phone) is kept once.

Deliberately NOT copied to the CSV: the export's `contact` block (name, email, phone)
and device identifiers (IMEI, device_id, server IP). The CSV is meant to be shared and
committed; the raw JSON is not.
"""
import argparse
import csv
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import config as cfg

COLUMNS = [
    "session_id", "carrier", "measurement_type", "uploaded_local", "test", "value", "unit",
    "timestamp_local", "lat", "lon", "technology", "roaming",
    # Extras the comparison does not need yet, but which explain *why* a test was slow.
    "horizontal_accuracy_m", "jitter_ms", "packet_loss_pct", "rsrp_dbm", "band",
    "device_model", "os", "app_version", "success", "test_id",
]

# The tests CellWatch can emit, in the order the app shows them.
TEST_ORDER = ("latency", "download", "upload")


def parse_utc(ts):
    # "2026-09-17T22:32:36.539Z" -> aware datetime. fromisoformat handles "Z" on 3.11+;
    # replace keeps 3.9/3.10 working.
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def local_iso(ts, tz):
    return parse_utc(ts).astimezone(tz).isoformat(timespec="seconds") if ts else ""


def technology_of(cells):
    # Highest generation reported by ANY cell, serving or neighbour. Deliberately generous
    # to the carrier: in 5G NSA the NR cell is listed without a cell id, so looking only at
    # the identified (serving) cell would score real 5G sessions as 4G misses. The cost is
    # that a visible-but-unused NR neighbour also reads as 5G, which can hide a miss but
    # never invent one.
    gens = {c.get("network_generation") for c in cells if c.get("network_generation")}
    for g in ("5G", "4G", "3G", "2G"):
        if g in gens:
            return g
    return ""


def serving_cells(cells):
    # CellWatch sets cell_connection = 0 on every cell, so that field cannot pick out the
    # serving cell. Android only reports the full cell id for the cell the phone is
    # registered on; neighbours come back with cell_id = null.
    return [c for c in cells if c.get("cell_id") is not None]


def location_of(test):
    # First fix with coordinates. Fixes are a couple of seconds either side of the test,
    # which is representative for a stationary measurement. Revisit for in-vehicle drives.
    for loc in test.get("locations") or []:
        if loc.get("latitude") not in (None, "") and loc.get("longitude") not in (None, ""):
            acc = loc.get("horizontal_accuracy")
            return (float(loc["latitude"]), float(loc["longitude"]),
                    round(acc, 1) if acc is not None else "")
    return "", "", ""


def rows_for(sub, category, tz):
    tests = sub.get("tests", {})
    mtype = f"{category} ({'In-Vehicle' if sub.get('in_vehicle_flag') else 'Stationary'})"
    common = {
        "session_id": sub["test_id"],
        "carrier": sub.get("provider_name", ""),
        "measurement_type": mtype,
        "uploaded_local": local_iso(sub.get("server_timestamp"), tz),
        "device_model": sub.get("model", ""),
        "os": sub.get("operating_system", ""),
        "app_version": sub.get("app_version", ""),
        "test_id": sub["test_id"],
    }
    for name in TEST_ORDER:
        t = tests.get(name)
        if not t:
            continue
        cells = t.get("cells") or []
        serving = serving_cells(cells)
        rsrp = [c["rsrp"] for c in serving if c.get("rsrp") is not None]
        lat, lon, acc = location_of(t)
        ok = t.get("success_flag", True)

        row = dict(common)
        row.update({
            "test": name,
            "timestamp_local": local_iso(t.get("timestamp"), tz),
            "lat": lat, "lon": lon, "horizontal_accuracy_m": acc,
            "technology": technology_of(cells),
            "roaming": "Yes" if t.get("network_roaming_flag") else "No",
            "rsrp_dbm": statistics.median(rsrp) if rsrp else "",
            "band": "+".join(sorted({str(c["spectrum_band"]) for c in serving
                                     if c.get("spectrum_band")})),
            "success": ok,
        })

        # A failed test gets a blank value rather than a partial number that would be
        # scored as if it were a real result. The notebook lists blanks separately.
        if name == "latency":
            # Microseconds in the export; the app (and the screenshot) show ms.
            rtt = t.get("round_trip_time")
            row["value"] = round(rtt / 1000, 1) if ok and rtt is not None else ""
            row["unit"] = "ms"
            if t.get("jitter") is not None:
                row["jitter_ms"] = round(t["jitter"] / 1000, 1)
            sent, got = t.get("packets_sent"), t.get("packets_received")
            if sent and got is not None:
                row["packet_loss_pct"] = round(100 * (sent - got) / sent, 1)
        else:
            # bytes_sec is BYTES per second; x8 -> bits. Deliberately not rounded (the app
            # shows whole Mbps): any rounding can lift a value just under a claim over it,
            # e.g. 34.996 -> 35.00. bytes_sec is an integer, so this has <= 6 decimals.
            bps = t.get("bytes_sec")
            row["value"] = bps * 8 / 1e6 if ok and bps is not None else ""
            row["unit"] = "Mbps"
        yield row


def json_files(inputs):
    # Files as given; folders expand to the .json files inside them.
    out = []
    for p in map(Path, inputs):
        out.extend(sorted(p.glob("*.json")) if p.is_dir() else [p])
    return out


def convert(srcs, dst, tz_name):
    tz = ZoneInfo(tz_name)
    subs, seen, dupes = [], set(), 0
    for src in srcs:
        data = json.loads(Path(src).read_text())
        category = data.get("submission_category", "CellWatch")
        for sub in data.get("submissions", []):
            if sub["test_id"] in seen:
                dupes += 1
                continue
            seen.add(sub["test_id"])
            subs.append((sub, category))
    # Oldest session first; tests within a session stay in app order. UTC "Z" strings
    # sort chronologically as plain text.
    subs.sort(key=lambda sc: sc[0].get("device_timestamp") or "")
    rows = [r for sub, category in subs for r in rows_for(sub, category, tz)]

    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    return rows, dupes


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("inputs", nargs="*", default=[cfg.CELLWATCH_RAW],
                    help="CellWatch JSON exports, or folders of them "
                         "(default: measurements/raw/)")
    ap.add_argument("-o", "--out", default=cfg.MEASUREMENTS_CSV,
                    help="output CSV (default: measurements/cellwatch_measurements.csv)")
    ap.add_argument("--tz", default=cfg.TIMEZONE,
                    help=f"timezone for the *_local columns (default: {cfg.TIMEZONE})")
    a = ap.parse_args()

    srcs = json_files(a.inputs)
    missing = [p for p in srcs if not p.is_file()]
    if not srcs or missing:
        raise SystemExit(f"No CellWatch export found: {', '.join(map(str, missing or a.inputs))}\n"
                         f"  -> put the JSON exports in {cfg.CELLWATCH_RAW}")
    rows, dupes = convert(srcs, a.out, a.tz)
    sessions = len({r["session_id"] for r in rows})
    blank = sum(r["value"] == "" for r in rows)
    notes = [f"{blank} failed test(s) left blank"] if blank else []
    if dupes:
        notes.append(f"{dupes} duplicate session(s) skipped")
    print(f"{len(srcs)} export(s): {len(rows)} tests from {sessions} session(s) -> {a.out}"
          + (f"  ({'; '.join(notes)})" if notes else ""), file=sys.stderr)


if __name__ == "__main__":
    main()
