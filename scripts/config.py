"""Project settings: folders, study area, data versions and the FCC speed tiers.

Change settings here rather than in the individual scripts. This module uses only the
standard library, so every script can import it, including the CellWatch converter.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read_env(path):
    # KEY=value lines from the gitignored .env file. Values are never printed.
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip().strip('"').strip("'")
    return env


_ENV = _read_env(ROOT / ".env")


def setting(name, default=None):
    """A value from the environment, else from .env, else `default`."""
    return os.environ.get(name) or _ENV.get(name) or default


# --- Folders ------------------------------------------------------------------------
# Downloaded and derived data (gitignored, about 1 GB). Defaults to ./data. To keep it
# somewhere else, e.g. outside a synced folder, set ABQ_DATA_DIR in .env.
DATA_DIR = Path(setting("ABQ_DATA_DIR", ROOT / "data")).expanduser()
RAW = DATA_DIR / "raw"
INTERIM = DATA_DIR / "interim"
PROCESSED = DATA_DIR / "processed"
MANIFEST = RAW / "MANIFEST.json"     # URL, size and SHA-256 of every download

# Our CellWatch measurements. Exports downloaded from the CellWatch website go in
# data/raw/cellwatch/; clean_measurements.py turns them into the tables in
# measurements/, which are committed.
CELLWATCH_RAW = RAW / "cellwatch"
MEASUREMENTS = ROOT / "measurements"
MEASUREMENTS_CSV = MEASUREMENTS / "cellwatch_measurements.csv"   # one row per session
SITES_CSV = MEASUREMENTS / "sites.csv"                           # one row per site

# Figures and tables written by the analysis scripts (committed, used in the report).
RESULTS = ROOT / "results"

# --- Study area ---------------------------------------------------------------------
STATE_FIPS = "35"            # New Mexico
COUNTY_FIPS = ["001"]        # Bernalillo
PLACE_NAME = "Albuquerque"   # NAME in the Census place file
CENSUS_YEAR = 2024           # Census boundary and road file vintage
ABQ_BBOX = (-106.95, 34.92, -106.40, 35.30)   # (min_lon, min_lat, max_lon, max_lat)
UTM13N = "EPSG:32613"        # metres; use for every distance and area
TIMEZONE = "America/Denver"

# Files made by download_data.py that the other scripts read.
CITY_FILE = INTERIM / "abq_place.geojson"
TRACTS_FILE = INTERIM / "abq_tracts.geojson"
BLOCK_GROUPS_FILE = INTERIM / "abq_block_groups.geojson"
ROADS_FILE = RAW / "geo" / f"tl_{CENSUS_YEAR}_{STATE_FIPS}{COUNTY_FIPS[0]}_roads.zip"
BDC_DIR = INTERIM / "fcc_bdc"     # FCC coverage hexagons clipped to Albuquerque
OOKLA_DIR = INTERIM / "ookla"     # Ookla tiles clipped to Albuquerque

# --- FCC Broadband Data Collection (BDC) --------------------------------------------
BDC_AS_OF_DATE = "2025-12-31"
# New Mexico mobile "Hexagon Coverage" files for BDC_AS_OF_DATE. To see what else is
# available: python scripts/download_data.py --list-fcc
BDC_FILE_IDS = [
    1794531, 1794730, 1794919,   # Verizon:  4G LTE, 5G-NR 7/1, 5G-NR 35/3
    1794385, 1794692, 1794862,   # T-Mobile: 4G LTE, 5G-NR 7/1, 5G-NR 35/3
    1794311, 1794635, 1794827,   # AT&T:     4G LTE, 5G-NR 7/1, 5G-NR 35/3
    1800209,                     # NM mobile summary by census place (CSV)
]
PROVIDER = {"131425": "Verizon", "130403": "T-Mobile", "130077": "AT&T"}  # FCC provider id
CARRIERS = ["Verizon", "T-Mobile", "AT&T"]

# A tier claims at least (download, upload) Mbps on technology of at least TIER_TECH
# (4 = 4G LTE, 5 = 5G-NR). TIER_LEVEL ranks the tiers for the maps.
TIERS = ["4G LTE 5/1", "5G-NR 7/1", "5G-NR 35/3"]
TIER_MIN = {"4G LTE 5/1": (5, 1), "5G-NR 7/1": (7, 1), "5G-NR 35/3": (35, 3)}
TIER_TECH = {"4G LTE 5/1": 4, "5G-NR 7/1": 5, "5G-NR 35/3": 5}
TIER_LEVEL = {"4G LTE 5/1": 1, "5G-NR 7/1": 2, "5G-NR 35/3": 3}

# --- Ookla Open Data ----------------------------------------------------------------
OOKLA_QUARTERS = ["2026Q2", "2026Q1", "2025Q4", "2025Q3"]   # newest first
