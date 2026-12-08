#!/usr/bin/env python3
"""Turn measurements copied from CellWatch app screenshots into export-format rows.

    python scripts/screenshots_to_csv.py

Reads every CSV in data/raw/cellwatch_screenshots/: one row per test (latency, download,
upload), typed exactly as the app's Measurement History screen shows it. Writes
data/raw/cellwatch/cellwatch_screenshots.csv in the CellWatch website-export format, so
clean_measurements.py reads it like any other export.

The rows follow the same rules as the website export (checked against sessions that are
in both the export and the app):
  - timestamp: the start of the upload test
  - lat / lon: the mean of the three tests' GPS fixes; a fix marked gps_ok = no is left out
  - conn_tag: the upload test's technology; "4G/5G" (5G with a 4G anchor) counts as 5G
Screenshots show whole Mbps and ms, and no jitter or packet loss (those stay blank).
A session already in a website export (same carrier, within a minute) is skipped, so a
fresh export replaces the screenshot copy when you rerun this script.
"""
import pandas as pd

import config as cfg

SRC = cfg.RAW / "cellwatch_screenshots"
DST = cfg.CELLWATCH_RAW / "cellwatch_screenshots.csv"
SAME_SESSION = pd.Timedelta(minutes=1)


def tag(tech):
    tech = str(tech).strip().upper()
    return "5G" if "5G" in tech else tech


def session_row(g):
    by_test = g.set_index("test")
    missing = {"latency", "download", "upload"} - set(by_test.index)
    if missing:
        raise SystemExit(f"{g.name}: no {sorted(missing)} row")
    fixes = g[g["gps_ok"].str.strip().str.lower() == "yes"]
    if fixes.empty:
        raise SystemExit(f"{g.name}: no usable GPS fix")
    techs = [by_test.at[t, "technology"] for t in ("upload", "download", "latency")]
    conn_tag = next(tag(t) for t in techs if pd.notna(t) and str(t).strip())
    carrier, start = g.name
    sid = f"screenshot-{carrier.replace('&', '')}-{start:%Y%m%d-%H%M%S}"
    upload_at = by_test.at["upload", "time"]
    return pd.Series({
        "hex_idx": "", "id": sid, "group_id": sid, "provider": carrier, "conn_tag": conn_tag,
        "timestamp": upload_at.tz_convert("UTC").isoformat(timespec="milliseconds"),
        "lat": round(fixes["lat"].mean(), 10), "lon": round(fixes["lon"].mean(), 10),
        "down_mbps": by_test.at["download", "value"], "up_mbps": by_test.at["upload", "value"],
        "ping_ms": by_test.at["latency", "value"], "jitter_ms": "", "loss_pct": "",
    })


def main():
    files = sorted(SRC.glob("*.csv"))
    if not files:
        raise SystemExit(f"No screenshot tables in {SRC}")
    tests = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    for col in ("session_start", "time"):
        tests[col] = pd.to_datetime(tests[col]).dt.tz_localize(cfg.TIMEZONE)
    rows = tests.groupby(["carrier", "session_start"]).apply(session_row).reset_index(drop=True)
    rows = rows.drop_duplicates("id")

    # Skip sessions a real website export already has.
    exports = [p for p in sorted(cfg.CELLWATCH_RAW.glob("*.csv")) if p != DST]
    if exports:
        real = pd.concat([pd.read_csv(p, usecols=["provider", "timestamp"]) for p in exports])
        real_t = pd.to_datetime(real["timestamp"], utc=True)
        t = pd.to_datetime(rows["timestamp"], utc=True)
        dup = [((real["provider"] == p) & ((real_t - ti).abs() < SAME_SESSION)).any()
               for p, ti in zip(rows["provider"], t)]
        if any(dup):
            print(f"Skipping {sum(dup)} session(s) already in a website export.")
        rows = rows[[not d for d in dup]]

    DST.parent.mkdir(parents=True, exist_ok=True)
    rows.sort_values("timestamp").to_csv(DST, index=False)
    print(f"{len(rows)} session(s) from {len(files)} screenshot table(s) -> {DST.relative_to(cfg.ROOT)}")


if __name__ == "__main__":
    main()
