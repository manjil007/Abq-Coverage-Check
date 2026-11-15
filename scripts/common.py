"""Functions shared by the scripts in this folder.

- Loading: the city boundary, the FCC claims and our CellWatch measurements.
- Ookla: quadkey maths for its zoom-16 map tiles.
- Output: number formatting and saving figures and tables.
"""
import math
from pathlib import Path

import geopandas as gpd
import matplotlib
import pandas as pd

matplotlib.use("Agg")   # the scripts write image files and never open a window
import matplotlib.pyplot as plt  # noqa: E402  (must come after choosing the backend)

import config as cfg  # noqa: E402

# Colours shared by every figure.
INK, INK_MUTED, GRID = "#0b0b0b", "#52514e", "#d8d7d2"

# CellWatch writes carrier names in lower case; map every spelling we expect to see.
CARRIER_ALIASES = {
    "verizon": "Verizon",
    "t-mobile": "T-Mobile", "tmobile": "T-Mobile", "t mobile": "T-Mobile",
    "at&t": "AT&T", "att": "AT&T", "at and t": "AT&T",
}


def require(path, hint):
    """Return `path`, or stop with a hint on how to create it."""
    if not Path(path).exists():
        raise SystemExit(f"Missing {path}\n  -> {hint}")
    return path


# --- FCC file names -----------------------------------------------------------------

def carrier_of(path):
    # bdc_35_<provider id>_... -> carrier name
    return cfg.PROVIDER[Path(path).name.split("_")[2]]


def tier_of(path):
    name = Path(path).name
    if "4GLTE" in name:
        return "4G LTE 5/1"
    if "35_3" in name:
        return "5G-NR 35/3"
    return "5G-NR 7/1"


def tech_rank(tech):
    # "4G", "LTE", "5G", "5G NSA", "NR" ... -> 2 to 5. Unknown -> None.
    t = str(tech).upper()
    if "5G" in t or "NR" in t:
        return 5
    if "4G" in t or "LTE" in t:
        return 4
    if "3G" in t:
        return 3
    if "2G" in t:
        return 2
    return None


# --- Loading ------------------------------------------------------------------------

def load_city(crs=cfg.UTM13N):
    require(cfg.CITY_FILE, "run: python scripts/download_data.py --steps census")
    return gpd.read_file(cfg.CITY_FILE).to_crs(crs)


def claim_files():
    """The clipped FCC coverage files, one per carrier and tier."""
    files = sorted(cfg.BDC_DIR.glob("*.gpkg"))
    if not files:
        raise SystemExit(f"No FCC coverage files in {cfg.BDC_DIR}\n"
                         "  -> run: python scripts/download_data.py --steps fcc")
    return files


def load_claims():
    """Every FCC claim (all carriers, all tiers) in one GeoDataFrame, so that one
    spatial join answers "what does each carrier claim here?"."""
    frames = []
    for f in claim_files():
        g = gpd.read_file(f, columns=["mindown", "minup", "minsignal", "environmnt",
                                      "h3_res9_id"])
        g["carrier"] = carrier_of(f)
        g["tier"] = tier_of(f)
        frames.append(g)
    return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=frames[0].crs)


def load_measurements(csv_path):
    """CellWatch tests as points, one row per test (latency, download, upload).

    Failed tests have no value (the converter leaves them blank); they are listed and
    left out rather than scored.
    """
    require(csv_path, "convert the CellWatch exports first: "
                      "python scripts/cellwatch_json_to_csv.py")
    meas = pd.read_csv(csv_path)

    meas["carrier"] = meas["carrier"].str.strip().str.lower().map(CARRIER_ALIASES)
    if meas["carrier"].isna().any():
        raise ValueError(f"Unrecognised carrier name(s) in {Path(csv_path).name}; "
                         "add them to CARRIER_ALIASES in scripts/common.py.")

    meas["test"] = meas["test"].str.strip().str.lower()
    # utc=True, then back to local: September (-06:00) and November (-07:00) offsets in
    # one column make a plain to_datetime raise under pandas 3.
    meas["timestamp_local"] = (pd.to_datetime(meas["timestamp_local"], utc=True)
                               .dt.tz_convert(cfg.TIMEZONE))
    meas["tech_rank"] = meas["technology"].map(tech_rank)
    meas["in_vehicle"] = meas["measurement_type"].str.contains("vehicle", case=False, na=False)

    failed = meas[meas["value"].isna()]
    if len(failed):
        print(f"{len(failed)} test(s) with no result, left out of the scoring:")
        print(failed[["session_id", "carrier", "test", "timestamp_local"]].to_string(index=False))
        print()
    meas = meas[meas["value"].notna()].reset_index(drop=True)

    return gpd.GeoDataFrame(meas, geometry=gpd.points_from_xy(meas["lon"], meas["lat"]),
                            crs="EPSG:4326")


def session_table(meas):
    """One row per session with its three results.

    The location and technology come from the download test, so the maps and the FCC
    verdict use the same point (CellWatch normally records one fix for all three tests).
    """
    order = {"download": 0, "upload": 1, "latency": 2}
    sess = (meas.assign(_o=meas["test"].map(order)).sort_values(["session_id", "_o"])
            .groupby("session_id")
            .agg(carrier=("carrier", "first"), lat=("lat", "first"), lon=("lon", "first"),
                 technology=("technology", "first"))
            .reset_index())
    for t in ("download", "upload", "latency"):
        sess[t] = sess["session_id"].map(
            meas[meas["test"] == t].groupby("session_id")["value"].first())
    return sess


# --- Ookla quadkeys -------------------------------------------------------------------
# Ookla tiles are identified by Bing quadkeys. A zoom-16 quadkey has 16 digits, and a
# tile inside a coarser tile shares that tile's quadkey as a prefix.

def lonlat_to_tile(lon, lat, z):
    lat = max(min(lat, 85.05112878), -85.05112878)
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    s = math.sin(math.radians(lat))
    y = int((0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def tile_to_quadkey(x, y, z):
    out = []
    for i in range(z, 0, -1):
        d, mask = 0, 1 << (i - 1)
        if x & mask:
            d += 1
        if y & mask:
            d += 2
        out.append(str(d))
    return "".join(out)


def quadkey_to_tile(qk):
    x = y = 0
    z = len(qk)
    for i, ch in enumerate(qk):
        mask = 1 << (z - i - 1)
        d = int(ch)
        if d & 1:
            x |= mask
        if d & 2:
            y |= mask
    return x, y, z


def tile_bounds(x, y, z):
    # -> (min_lon, min_lat, max_lon, max_lat) in WGS84
    n = 2 ** z
    lon1 = x / n * 360.0 - 180.0
    lon2 = (x + 1) / n * 360.0 - 180.0
    lat1 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    lat2 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    return lon1, min(lat1, lat2), lon2, max(lat1, lat2)


def bbox_quadkeys(bbox, z):
    """Quadkeys of every zoom-z tile covering bbox = (min_lon, min_lat, max_lon, max_lat)."""
    min_lon, min_lat, max_lon, max_lat = bbox
    x0, y0 = lonlat_to_tile(min_lon, max_lat, z)   # NW corner
    x1, y1 = lonlat_to_tile(max_lon, min_lat, z)   # SE corner
    return sorted(
        tile_to_quadkey(x, y, z)
        for x in range(min(x0, x1), max(x0, x1) + 1)
        for y in range(min(y0, y1), max(y0, y1) + 1)
    )


# --- Output ---------------------------------------------------------------------------

def fmt_mbps(v):
    # Rounded DOWN for display, so a printed "35" always means at least 35 Mbps.
    if pd.isna(v):
        return "n/a"
    return f"{math.floor(v * 1000) / 1000:.3f}".rstrip("0").rstrip(".")


def fmt_signed(v):
    return fmt_mbps(v) if pd.isna(v) or v < 0 else "+" + fmt_mbps(v)


def save_figure(fig, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"-> {path}")


def save_table(df, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    print(f"-> {path}")
