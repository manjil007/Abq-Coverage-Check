# Albuquerque Mobile Coverage: FCC Claims vs. Measurements

CS 585 Computer Networks, Fall 2026, Group 1: Ellie Larence, Emi Rueth, Cecilia Quinto,
Manjil Pradhan.

We compare the mobile coverage the FCC National Broadband Map claims in Albuquerque
(4G LTE 5/1, 5G-NR 7/1 and 5G-NR 35/3 Mbps, per carrier) with speed tests we run using
the CellWatch Android app. Ookla Open Data gives context on what other users see nearby.

## Repository layout

```
scripts/                      the pipeline, run in the order below
  config.py                   settings: folders, study area, FCC file ids, Ookla quarters
  common.py                   shared loaders and helpers
  download_data.py            1. download FCC, Ookla, Census and tower data; clip to Albuquerque
  analyze_coverage.py         2. what the FCC map claims; candidate measurement sites
  cellwatch_json_to_csv.py    3. convert CellWatch exports into one CSV
  compare_measurements.py     4. score each measurement against the FCC claim (+ Ookla)
  make_maps.py                5. maps of claimed vs. measured tier
measurements/
  raw/                        CellWatch JSON exports (not committed: personal details)
  cellwatch_measurements.csv  all measurements, converted (committed)
results/
  figures/  tables/           output of steps 2, 4 and 5 (committed)
report/                       final report (LaTeX)
data/                         downloaded data, ~1.2 GB (not committed except MANIFEST.json)
archive/                      old notebooks and files (local only, not committed)
TODO.md                       open items
```

## Quick start

From a fresh clone, these commands rebuild everything (details for each step below):

```bash
python3.12 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                      # add your FCC username and token (step 2)
python scripts/download_data.py           # download all data (~1.2 GB)
python scripts/analyze_coverage.py
python scripts/cellwatch_json_to_csv.py   # needs CellWatch exports in measurements/raw/
python scripts/compare_measurements.py
python scripts/make_maps.py
```

## 1. Set up Python

You need Python 3.12 (we tested with 3.12.12; 3.11+ should also work). From the
project folder:

```bash
python3.12 -m venv venv           # create the environment in ./venv (gitignored)
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

Run `source venv/bin/activate` again in every new terminal, or call `venv/bin/python`
directly instead of `python`.

## 2. Get FCC credentials

The FCC coverage files need a free FCC account and API token. Everything else downloads
without an account.

1. Register at [fcc.gov/BroadbandData](https://www.fcc.gov/BroadbandData) (FCC User
   Registration). Approval can take a while, so do this early.
2. Sign in at [broadbandmap.fcc.gov](https://broadbandmap.fcc.gov), open
   **Manage API Access**, and click **Generate** to create a token.
3. Copy the template and fill in your account email and the token:

   ```bash
   cp .env.example .env
   ```

   ```
   FCC_BDC_USERNAME=your-fcc-account-email
   FCC_BDC_HASH_VALUE=your-token
   ```

Each member uses their own token. `.env` is gitignored: never commit it or paste its
contents anywhere.

## 3. Download the data

```bash
python scripts/download_data.py
```

This downloads about 1.2 GB into `./data` (gitignored) and clips everything to
Albuquerque:

| Step | Source | Account | Saved to |
|---|---|---|---|
| `census` | Census 2024 boundaries and roads | no | `data/raw/geo/`, then `data/interim/abq_*.geojson` |
| `fcc` | FCC BDC mobile coverage, 3 carriers x 3 tiers | **yes** (step 2) | `data/raw/fcc_bdc/`, then `data/interim/fcc_bdc/*.gpkg` |
| `ookla` | Ookla Open Data, 4 quarters | no | `data/interim/ookla/`, `data/processed/abq_bg_ookla_*.geojson` |
| `towers` | HIFLD cell-tower locations | no | `data/raw/hifld/` |

- **Run one step at a time** with `--steps`, e.g. `python scripts/download_data.py --steps census ookla`
  (handy while waiting for FCC approval). `ookla` needs `census` to have run first.
- **Rerunning is safe**: files already on disk are skipped, so only missing files are
  downloaded. Delete a file to fetch it again.
- **Every download is logged** in `data/raw/MANIFEST.json` (URL, size, SHA-256); this
  file is committed so we all know which data version was used.
- **Store the data elsewhere** (e.g. outside OneDrive or Dropbox, which can lock large
  files mid-download): add `ABQ_DATA_DIR=~/abq_net_data` to `.env`.
- **Change what is downloaded** (FCC files, Ookla quarters, study area) in
  `scripts/config.py`. `python scripts/download_data.py --list-fcc` lists the FCC files
  available.

If a step fails, the message says why: missing or wrong FCC credentials (`HTTP 401`),
no internet, or a missing earlier step.

## 4. Add CellWatch measurements

1. In the CellWatch app, export your measurements as JSON.
2. Save the file in `measurements/raw/` with a distinct name, e.g.
   `cellwatch-emi-2026-11-12.json` (the app names every export the same).
3. Convert all exports into one CSV:

   ```bash
   python scripts/cellwatch_json_to_csv.py
   ```

   This writes `measurements/cellwatch_measurements.csv`. A session that appears in more
   than one export is counted once. Raw exports contain your name, email and phone, so
   `measurements/raw/` is gitignored; the CSV leaves those out and is committed.

## 5. Run the analysis

```bash
python scripts/analyze_coverage.py       # what the FCC map claims; candidate sites
python scripts/compare_measurements.py   # each measurement vs. the FCC claim (+ Ookla)
python scripts/make_maps.py              # claimed vs. measured maps
```

| Script | Writes |
|---|---|
| `analyze_coverage.py` | `results/tables/fcc_*.csv`, `ookla_by_claims.csv`, `candidate_sites.csv`; `results/figures/fcc_*.png`, `ookla_vs_claims.png` |
| `compare_measurements.py` | `results/tables/tests_vs_fcc.csv`, `sessions_vs_fcc.csv`, `sessions_vs_ookla.csv` (and prints a plain-language summary) |
| `make_maps.py` | `results/figures/map_overview.png`, `map_sites.png`; `results/tables/claimed_vs_measured.csv` |

`analyze_coverage.py` needs only the downloaded data; the other two also need the
measurements CSV from step 4. Each script has `--help`. After new measurements, rerun
`cellwatch_json_to_csv.py`, `compare_measurements.py` and `make_maps.py`.

**Figures in the report.** When `report/main.tex` is compiled locally it picks up
figures from `results/figures/`. On Overleaf, upload them to `report/figures/`.

## How a measurement is scored

- Each speed test is matched to the FCC hexagon at its GPS point, and compared with
  every tier its carrier claims there.
- A test meets a tier if its speed is at least the claimed minimum **and** the phone was
  on the claimed technology or better (a fast 4G result does not meet a 5G claim).
- A session meets a tier only if its download **and** upload both meet it.
- The margin (measured minus claimed, in Mbps) is the headline number, not pass/fail.
- Ookla pools all carriers, so it is context only: each session is compared with the
  test-weighted average of Ookla tiles within 1 km.
- On the maps, the outlined hexagon is the measured one. Paler hexagons around it (out
  to 600 m) are **not** measurements.

## Data notes

- **FCC BDC mobile coverage**, as of 2025-12-31 (file version 15 Sep 2026), for
  Verizon, T-Mobile and AT&T. These are the carriers' modelled coverage, not
  measurements, published on the H3 resolution-9 hexagon grid (about 0.1 km^2, roughly
  350 m across). One row = one hexagon, one carrier, one tier. Columns: `mindown` /
  `minup` (claimed minimum Mbps), `minsignal` (signal the model assumed, dBm),
  `technology` (400 = 4G LTE, 500 = 5G-NR), `h3_res9_id` (shared across carriers), and
  `environmnt`: 0 = outdoor stationary only, 1 = outdoor stationary **and** in-vehicle.
  Because it is cumulative, outdoor-stationary coverage is every row.
- **Ookla Open Data** (mobile), 2025 Q3 to 2026 Q2: quarterly averages on zoom-16 tiles
  (about 610 m). All carriers pooled; tests are self-selected.
- **Census** 2024 cartographic boundaries: the city limits, plus the tracts and block
  groups whose centroid is inside them. Roads are for orientation on the maps.
- **HIFLD cell towers**: locations only, incomplete; downloaded but not used yet.
- Distances and areas are computed in UTM zone 13N (EPSG:32613).
- `data/raw/MANIFEST.json` records the URL, size and SHA-256 of every download.

**Privacy.** CellWatch exports include the submitter's name, email, phone number and
device identifiers. The converter drops them; keep raw exports in `measurements/raw/`,
which is gitignored.

## Report

`report/main.tex` with `report/references.bib`. Build with
`cd report && latexmk -pdf main.tex`, or upload the folder to Overleaf.
