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


def load_sessions(csv_path=cfg.MEASUREMENTS_CSV):
    """Our cleaned measurements, one row per session (see clean_measurements.py).

    lat / lon is the visit location shared by the phones measured together.
    """
    require(csv_path, "clean the CellWatch exports first: "
                      "python scripts/clean_measurements.py")
    s = pd.read_csv(csv_path)
    s["local_time"] = pd.to_datetime(s["local_time"]).dt.tz_localize(cfg.TIMEZONE)
    s["tech_rank"] = s["technology"].map(tech_rank)
    # All sessions are scored as stationary, against every claimed hexagon: the group
    # chose not to separate stationary and in-vehicle tests.
    s["in_vehicle"] = False
    return s


# Test name -> (column in the sessions table, unit)
TESTS = {"download": ("download_mbps", "Mbps"), "upload": ("upload_mbps", "Mbps"),
         "latency": ("latency_ms", "ms")}


def session_tests(sessions):
    """One row per test (download, upload, latency) as points, for scoring each test
    against the FCC claims. A missing value is listed and left out."""
    keep = ["session_id", "site", "carrier", "technology", "tech_rank",
            "in_vehicle", "local_time", "lat", "lon"]
    frames = []
    for test, (col, unit) in TESTS.items():
        f = sessions[keep].copy()
        f["test"], f["value"], f["unit"] = test, sessions[col], unit
        frames.append(f)
    t = pd.concat(frames, ignore_index=True)

    missing = t[t["value"].isna()]
    if len(missing):
        print(f"{len(missing)} test(s) with no value, left out of the scoring:")
        print(missing[["site", "carrier", "test", "local_time"]].to_string(index=False), "\n")
    t = t[t["value"].notna()].reset_index(drop=True)
    return gpd.GeoDataFrame(t, geometry=gpd.points_from_xy(t["lon"], t["lat"]),
                            crs="EPSG:4326")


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
    # Rounded DOWN for display, so a printed "35" always means at least 35 Mbps. The
    # tiny epsilon stops float error (39.946 - 35 = 4.94599...) from losing 0.001.
    if pd.isna(v):
        return "n/a"
    return f"{math.floor(v * 1000 + 1e-9) / 1000:.3f}".rstrip("0").rstrip(".")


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
