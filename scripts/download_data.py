#!/usr/bin/env python3
"""Download every dataset the project uses and clip it to Albuquerque.

    python scripts/download_data.py                  # every step
    python scripts/download_data.py --steps ookla    # just one step
    python scripts/download_data.py --list-fcc       # show the FCC files you can pick

Steps, always run in this order:

  census  Census boundary and road files. Builds the city boundary, and the tracts and
          block groups whose centroid is inside the city (centroid, not intersection:
          intersection pulls in large desert tracts that barely touch the city).
  fcc     FCC BDC mobile coverage files listed in config.BDC_FILE_IDS, clipped to the
          Albuquerque bounding box. Needs FCC_BDC_USERNAME and FCC_BDC_HASH_VALUE in
          .env, unless the files are already on disk.
  ookla   Ookla Open Data mobile tiles for config.OOKLA_QUARTERS, filtered to
          Albuquerque, then averaged per block group (weighted by number of tests).
  towers  HIFLD cell-tower locations in the Albuquerque bounding box.

Files already on disk are not downloaded again; delete one to fetch it fresh. Clipped
and joined files are rebuilt on every run. Each download is recorded (URL, size,
SHA-256) in data/raw/MANIFEST.json, which pins the exact data version we analysed.
"""
import argparse
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests

import config as cfg
from common import bbox_quadkeys, quadkey_to_tile, tile_bounds

STEPS = ["census", "fcc", "ookla", "towers"]

BDC_API = "https://bdc.fcc.gov/api/public/map"
OOKLA_S3 = "https://ookla-open-data.s3.amazonaws.com/parquet/performance/type=mobile"
HIFLD_URL = ("https://services2.arcgis.com/FiaPA4ga0iQKduv3/arcgis/rest/services/"
             "Cellular_Towers_in_the_United_States/FeatureServer/0/query")
PREFIX_Z = 12   # zoom of the quadkey prefix used to select Albuquerque (~8 km tiles)


# --- Download helper ------------------------------------------------------------------

def sha256_of(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def record_manifest(path, **entry):
    # Keys are relative to the data folder, so the manifest survives moving it.
    manifest = json.loads(cfg.MANIFEST.read_text()) if cfg.MANIFEST.exists() else {}
    manifest[str(Path(path).relative_to(cfg.DATA_DIR))] = {
        "recorded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}
    cfg.MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    cfg.MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True))


def download(url, dest, headers=None, **manifest_extra):
    """Stream `url` to `dest` and record it in the manifest. Returns dest, or None on
    failure. A file already on disk is kept as is."""
    dest = Path(dest)
    if dest.exists():
        print(f"  [skip] {dest.name} (already on disk)")
        return dest

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")   # never leave a half-written file in place
    t0 = time.time()
    try:
        with requests.get(url, headers=headers or {}, stream=True, timeout=180) as r:
            if r.status_code != 200:
                print(f"  [FAIL] {dest.name}: HTTP {r.status_code} {r.text[:300]}")
                return None
            if "json" in (r.headers.get("Content-Type") or "").lower():
                # An API sending JSON where a file was expected is almost always an
                # authentication or permission problem.
                print(f"  [FAIL] {dest.name}: expected a file, got JSON: {r.text[:300]}")
                return None
            total = int(r.headers.get("Content-Length") or 0)
            got = next_tick = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
                    got += len(chunk)
                    if got >= next_tick:          # one progress line per 10 MB
                        next_tick = got + 10_000_000
                        of = f" / {total / 1e6:.1f}" if total else ""
                        print(f"\r  [get ] {dest.name}  {got / 1e6:.1f}{of} MB", end="")
    except (requests.RequestException, OSError) as e:
        tmp.unlink(missing_ok=True)
        print(f"\n  [FAIL] {dest.name}: {type(e).__name__}: {e}")
        return None

    tmp.replace(dest)
    size = dest.stat().st_size
    print(f"\r  [ok  ] {dest.name}  {size:,} bytes in {time.time() - t0:.1f} s" + " " * 20)
    record_manifest(dest, url=url, bytes=size, sha256=sha256_of(dest), **manifest_extra)
    return dest


def read_zip(path, **kwargs):
    return gpd.read_file(f"zip://{Path(path).as_posix()}", **kwargs)


# --- census -----------------------------------------------------------------------

def step_census():
    print("\n== Census boundaries and roads")
    year, state = cfg.CENSUS_YEAR, cfg.STATE_FIPS
    # Generalised cartographic-boundary files: far smaller than full TIGER/Line, and
    # the detail they drop is well below anything we measure.
    cb = f"https://www2.census.gov/geo/tiger/GENZ{year}/shp"
    tl = f"https://www2.census.gov/geo/tiger/TIGER{year}"
    urls = {
        "place": f"{cb}/cb_{year}_{state}_place_500k.zip",
        "tract": f"{cb}/cb_{year}_{state}_tract_500k.zip",
        "bg": f"{cb}/cb_{year}_{state}_bg_500k.zip",
    }
    for county in cfg.COUNTY_FIPS:   # roads are for orientation on the maps
        urls[f"roads_{county}"] = f"{tl}/ROADS/tl_{year}_{state}{county}_roads.zip"
    files = {k: download(u, cfg.RAW / "geo" / Path(u).name) for k, u in urls.items()}
    if not all(files[k] for k in ("place", "tract", "bg")):
        raise SystemExit("Census download failed; see the messages above.")

    places = read_zip(files["place"])
    city = places[places["NAME"] == cfg.PLACE_NAME].to_crs("EPSG:4269")
    if city.empty:
        raise SystemExit(f"No place named {cfg.PLACE_NAME!r} in {files['place'].name}.")
    print(f"{cfg.PLACE_NAME}: GEOID {city.iloc[0]['GEOID']}, "
          f"{city.to_crs(cfg.UTM13N).geometry.area.sum() / 1e6:,.1f} km^2")
    cfg.CITY_FILE.parent.mkdir(parents=True, exist_ok=True)
    city.to_file(cfg.CITY_FILE, driver="GeoJSON")
    city_shape = city.geometry.union_all()

    def inside_city(gdf, label):
        gdf = gdf.to_crs("EPSG:4269")
        gdf = gdf[gdf["COUNTYFP"].isin(cfg.COUNTY_FIPS)]
        # Centroids in a projected CRS: centroids computed in degrees are skewed.
        cent = gdf.to_crs(cfg.UTM13N).geometry.centroid.to_crs("EPSG:4269")
        keep = gdf[cent.within(city_shape).values].copy()
        keep["area_km2"] = keep.to_crs(cfg.UTM13N).geometry.area / 1e6
        print(f"{label:<13} {len(gdf):4d} in the county -> {len(keep):4d} in the city "
              f"(median {keep['area_km2'].median():.2f} km^2)")
        return keep

    inside_city(read_zip(files["tract"]), "tracts").to_file(cfg.TRACTS_FILE, driver="GeoJSON")
    inside_city(read_zip(files["bg"]), "block groups").to_file(cfg.BLOCK_GROUPS_FILE,
                                                               driver="GeoJSON")
    print(f"-> {cfg.CITY_FILE.parent}")


# --- fcc ------------------------------------------------------------------------------

def bdc_headers():
    user = cfg.setting("FCC_BDC_USERNAME")
    token = cfg.setting("FCC_BDC_HASH_VALUE")
    if not (user and token):
        raise SystemExit(
            "FCC credentials are not set. Copy .env.example to .env and fill in\n"
            "FCC_BDC_USERNAME and FCC_BDC_HASH_VALUE (see README, 'FCC credentials').")
    return {"username": user, "hash_value": token, "Accept": "application/json"}


def bdc_get(path):
    r = requests.get(f"{BDC_API}{path}", headers=bdc_headers(), timeout=120)
    if r.status_code == 401:
        raise SystemExit("HTTP 401 from the FCC API: check FCC_BDC_USERNAME and "
                         "FCC_BDC_HASH_VALUE in .env.")
    r.raise_for_status()
    resp = r.json()
    return resp.get("data", resp) if isinstance(resp, dict) else resp


def fcc_listing(refresh=False):
    """Every file the FCC publishes for BDC_AS_OF_DATE. Saved on first use, so later
    runs (and the exact file names we analysed) do not depend on the API."""
    path = cfg.RAW / "fcc_bdc" / f"listing_{cfg.BDC_AS_OF_DATE}.json"
    if path.exists() and not refresh:
        return json.loads(path.read_text())
    listing = bdc_get(f"/downloads/listAvailabilityData/{cfg.BDC_AS_OF_DATE}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(listing, indent=2))
    print(f"-> {path} ({len(listing):,} files)")
    return listing


def list_fcc(refresh=False):
    df = pd.DataFrame(fcc_listing(refresh))
    mobile = df[(df["technology_type"] == "Mobile Broadband")
                & (df["state_fips"] == cfg.STATE_FIPS)
                & (df["subcategory"] == "Hexagon Coverage")].copy()
    mobile["selected"] = mobile["file_id"].astype(int).isin(cfg.BDC_FILE_IDS).map(
        {True: "yes", False: ""})
    cols = ["file_id", "provider_name", "technology_code_desc", "speed_tier",
            "record_count", "selected"]
    print(f"New Mexico mobile coverage files, as of {cfg.BDC_AS_OF_DATE}:\n")
    print(mobile.sort_values(["provider_name", "technology_code_desc", "speed_tier"])[cols]
          .to_string(index=False))
    print("\nTo change the selection, edit BDC_FILE_IDS in scripts/config.py.")


def step_fcc(refresh=False):
    print(f"\n== FCC BDC mobile coverage, as of {cfg.BDC_AS_OF_DATE}")
    listing = fcc_listing(refresh)
    wanted = {str(i) for i in cfg.BDC_FILE_IDS}
    targets = [r for r in listing if str(r.get("file_id")) in wanted]
    missing = wanted - {str(r["file_id"]) for r in targets}
    if missing:
        print(f"Not in the listing for {cfg.BDC_AS_OF_DATE}: {sorted(missing)}")

    cfg.BDC_DIR.mkdir(parents=True, exist_ok=True)
    for row in targets:
        fid = row["file_id"]
        name = row.get("file_name") or f"bdc_{fid}"
        if not name.lower().endswith((".zip", ".gz", ".csv", ".gpkg")):
            name += ".zip"
        dest = cfg.RAW / "fcc_bdc" / cfg.BDC_AS_OF_DATE / name
        p = download(f"{BDC_API}/downloads/downloadFile/availability/{fid}", dest,
                     headers=None if dest.exists() else bdc_headers(),
                     file_id=fid, bdc_as_of=cfg.BDC_AS_OF_DATE, bdc_record=row)
        if p and row.get("subcategory") == "Hexagon Coverage":
            clip_bdc(p)


def clip_bdc(path):
    # The bounding box is applied while reading, so only Albuquerque hexagons are loaded.
    gdf = read_zip(path, bbox=cfg.ABQ_BBOX)
    if gdf.empty:
        print("         no hexagons in the Albuquerque bounding box")
        return
    gdf["source_file"] = path.name
    gdf["bdc_as_of"] = cfg.BDC_AS_OF_DATE
    out = cfg.BDC_DIR / (path.stem + "_abq.gpkg")
    gdf.to_file(out, driver="GPKG")
    print(f"         {len(gdf):,} hexagons -> {out.name}")


# --- ookla ----------------------------------------------------------------------------

def ookla_url(tag):
    year, quarter = int(tag[:4]), int(tag[-1])
    month = {1: "01", 2: "04", 3: "07", 4: "10"}[quarter]
    return (f"{OOKLA_S3}/year={year}/quarter={quarter}/"
            f"{year}-{month}-01_performance_mobile_tiles.parquet")


def fetch_ookla(tag):
    """Albuquerque tiles for one quarter (e.g. "2026Q2"), saved to data/interim/ookla."""
    out = cfg.OOKLA_DIR / f"ookla_mobile_abq_{tag}.parquet"
    if out.exists():
        print(f"  [skip] {out.name} (already on disk)")
        return pd.read_parquet(out)

    url = ookla_url(tag)
    prefixes = bbox_quadkeys(cfg.ABQ_BBOX, PREFIX_Z)
    print(f"  [{tag}] {url}")
    try:
        # Filter the ~180 MB national file remotely and pull only Albuquerque rows.
        import duckdb
        con = duckdb.connect()
        try:
            con.execute("INSTALL httpfs; LOAD httpfs;")
            in_list = ", ".join(f"'{p}'" for p in prefixes)
            lo, hi = prefixes[0], prefixes[-1] + "9" * (16 - PREFIX_Z)
            df = con.execute(f"""
                SELECT * FROM read_parquet('{url}')
                WHERE quadkey BETWEEN '{lo}' AND '{hi}'
                  AND substr(quadkey, 1, {PREFIX_Z}) IN ({in_list})
            """).fetchdf()
        finally:
            con.close()
    except Exception as e:  # duckdb missing, or the remote read failed
        print(f"  remote filter failed ({type(e).__name__}: {e}); downloading the whole file")
        p = download(url, cfg.RAW / "ookla" / f"{tag}_performance_mobile_tiles.parquet")
        if not p:
            return None
        df = pd.read_parquet(p)
        df = df[df["quadkey"].str[:PREFIX_Z].isin(set(prefixes))]

    if df.empty:
        print(f"  no Albuquerque tiles in {tag}")
        return None

    # Tile centre and Mbps columns.
    bounds = [tile_bounds(*quadkey_to_tile(q)) for q in df["quadkey"]]
    df = df.copy()
    df["lon_center"] = [(b[0] + b[2]) / 2 for b in bounds]
    df["lat_center"] = [(b[1] + b[3]) / 2 for b in bounds]
    df["avg_d_mbps"] = df["avg_d_kbps"] / 1000.0
    df["avg_u_mbps"] = df["avg_u_kbps"] / 1000.0

    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    print(f"  {len(df):,} tiles | median {df['avg_d_mbps'].median():.1f} Mbps down, "
          f"{df['avg_lat_ms'].median():.0f} ms | {int(df['tests'].sum()):,} tests")
    record_manifest(out, url=url, rows=len(df), bytes=out.stat().st_size)
    return df


def step_ookla():
    print("\n== Ookla Open Data, mobile")
    if not cfg.BLOCK_GROUPS_FILE.exists():
        raise SystemExit("Block groups missing: run with --steps census first.")
    bgs = gpd.read_file(cfg.BLOCK_GROUPS_FILE)
    cfg.PROCESSED.mkdir(parents=True, exist_ok=True)

    for tag in cfg.OOKLA_QUARTERS:
        df = fetch_ookla(tag)
        if df is None:
            continue
        # Assign each tile to a block group by its centre point.
        pts = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df["lon_center"], df["lat_center"]),
                               crs="EPSG:4326").to_crs(bgs.crs)
        j = gpd.sjoin(pts, bgs[["GEOID", "geometry"]], how="inner", predicate="within")
        if j.empty:
            print(f"  {tag}: no tiles inside a block group")
            continue

        # Weighted by tests: an unweighted mean would let a tile with one test count as
        # much as a tile with four hundred.
        metrics = {"dl_mbps": "avg_d_mbps", "ul_mbps": "avg_u_mbps", "lat_ms": "avg_lat_ms"}
        for col, src in metrics.items():
            j[f"_w_{col}"] = j[src] * j["tests"]
        agg = j.groupby("GEOID").agg(
            n_tiles=("quadkey", "size"),
            n_tests=("tests", "sum"),
            n_devices=("devices", "sum"),
            **{f"_w_{col}": (f"_w_{col}", "sum") for col in metrics},
        ).reset_index()
        for col in metrics:
            agg[col] = agg[f"_w_{col}"] / agg["n_tests"]
        agg = agg.drop(columns=[f"_w_{col}" for col in metrics])

        out = cfg.PROCESSED / f"abq_bg_ookla_{tag}.geojson"
        bgs.merge(agg, on="GEOID", how="left").to_file(out, driver="GeoJSON")
        print(f"  {tag}: {len(agg)} of {len(bgs)} block groups have tiles -> {out.name}")


# --- towers ---------------------------------------------------------------------------

def step_towers():
    # FCC-licensed tower registrations, republished by DHS (HIFLD). Locations only and
    # incomplete (no small cells), so treat distance to a tower as a rough proxy.
    print("\n== HIFLD cell towers")
    out = cfg.RAW / "hifld" / "abq_cell_towers.geojson"
    if out.exists():
        print(f"  [skip] {out.name} (already on disk)")
        return
    min_lon, min_lat, max_lon, max_lat = cfg.ABQ_BBOX
    r = requests.get(HIFLD_URL, timeout=60, params={
        "where": "1=1",
        "geometry": f"{min_lon},{min_lat},{max_lon},{max_lat}",
        "geometryType": "esriGeometryEnvelope",
        "inSR": 4326,
        "spatialRel": "esriSpatialRelIntersects",
        "outFields": "*",
        "f": "geojson",
    })
    if r.status_code != 200:
        print(f"  [FAIL] HTTP {r.status_code}: {r.text[:300]}")
        return
    fc = r.json()
    n = len(fc.get("features", []))
    if not n:
        print("  no towers returned")
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(fc))
    record_manifest(out, url=HIFLD_URL, rows=n)
    print(f"  {n} towers -> {out}")


# --- main -------------------------------------------------------------------------------

def summary():
    print(f"\nData folder: {cfg.DATA_DIR}")
    for label, root in (("raw", cfg.RAW), ("interim", cfg.INTERIM),
                        ("processed", cfg.PROCESSED)):
        files = [p for p in root.rglob("*") if p.is_file() and p.suffix != ".part"]
        size = sum(p.stat().st_size for p in files)
        print(f"  {label:<10} {len(files):3d} files  {size / 1e6:8.1f} MB")
    if cfg.MANIFEST.exists():
        print(f"Download record: {cfg.MANIFEST}")


def main():
    ap = argparse.ArgumentParser(
        description="Download the FCC, Ookla and Census data and clip it to Albuquerque.")
    ap.add_argument("--steps", nargs="+", choices=STEPS, default=STEPS,
                    help="which steps to run (default: all, in the order listed)")
    ap.add_argument("--list-fcc", action="store_true",
                    help="list the New Mexico mobile coverage files the FCC publishes, then stop")
    ap.add_argument("--refresh-listing", action="store_true",
                    help="fetch a new FCC file listing instead of the saved one")
    args = ap.parse_args()

    if args.list_fcc:
        list_fcc(args.refresh_listing)
        return

    synced = ("CloudStorage", "OneDrive", "Dropbox", "Google Drive")
    if any(part.startswith(synced) for part in cfg.DATA_DIR.resolve().parts):
        print("Note: the data folder is inside a synced folder. Large downloads there are "
              "slow,\nand the sync client can lock files mid-write. Set ABQ_DATA_DIR in "
              ".env to move it.")

    run = {"census": step_census, "fcc": lambda: step_fcc(args.refresh_listing),
           "ookla": step_ookla, "towers": step_towers}
    for step in STEPS:              # fixed order: ookla needs the census block groups
        if step in args.steps:
            run[step]()
    summary()


if __name__ == "__main__":
    main()
