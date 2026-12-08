# Albuquerque Mobile Coverage: FCC Claims vs. Measurements

CS 585 Computer Networks, Fall 2026, Group 1: Ellie Larence, Emi Rueth, Cecilia Quinto,
Manjil Pradhan.

The FCC National Broadband Map shows the mobile coverage each carrier claims, as minimum
speed tiers per hexagon: 4G LTE 5/1, 5G-NR 7/1 and 5G-NR 35/3 Mbps (download/upload).
We tested these claims in Albuquerque with the CellWatch Android app, using one phone each
for AT&T, T-Mobile and Verizon, at 20 sites visited in the morning, during the day and in
the evening. Each session is checked against its own carrier's claim at that spot. A
session meets a tier if both download and upload reach the claimed minimum, with the
phone on that technology or better.

## How to run it

You need Python 3.12 (3.11+ should also work).

```bash
python3.12 -m venv venv
venv/bin/pip install -r requirements.txt
./run_all.sh
```

`run_all.sh` runs every step in order, from the raw data to the maps:

| Step | Script | What it does |
|---|---|---|
| 1 | `download_data.py` | Downloads the FCC coverage, Census, Ookla and tower data, clipped to Albuquerque |
| 2 | `analyze_coverage.py` | Summarizes what the FCC map claims in the city |
| 3 | `screenshots_to_csv.py` | Converts measurements copied from app screenshots into CSV rows |
| 4 | `clean_measurements.py` | Cleans the CellWatch data and groups sessions into visits and sites |
| 5 | `compare_measurements.py` | Compares each session with the FCC claim at its location |
| 6 | `make_maps.py` | Draws the claimed vs. measured coverage maps |
| 7 | `draw_pipeline.py` | Draws the analysis pipeline figure |

Files already on disk are not downloaded again, and `./run_all.sh --skip-download` works
offline once the data is there. To download the FCC files yourself, you need a free FCC
API token: copy `.env.example` to `.env` and fill in your FCC username and token. Never
commit `.env`.

The raw CellWatch files (`data/raw/cellwatch/`) are not in the repository. Without them,
steps 3 and 4 are skipped and the committed `measurements/cellwatch_measurements.csv` is
used. The sessions in `cellwatch_additional.csv` are described in the report's
Limitations section.

## Where things are

```
run_all.sh      runs the whole analysis
scripts/        the pipeline (settings in config.py)
measurements/   cleaned measurements: one row per session, and one per site
results/        tables/ and figures/ (maps, site maps, pipeline figure)
report/         final report (LaTeX)
slides/         presentation material
data/           downloaded data, about 1 GB (not committed)
```
