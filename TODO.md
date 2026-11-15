# To do

## Data

- [ ] Collect the rest of the team's CellWatch exports. Save each in `measurements/raw/`
      and rerun steps 3 to 5 (see README). Right now there is **one session** from **one
      carrier** (Verizon), so every map shows a single hexagon.
- [x] Accept several exports at once: the converter merges every export in
      `measurements/raw/` and keeps each session once.
- [ ] Get at least one export recorded on **5G**. Every cell in the current export is LTE,
      so the converter's 5G detection (any 5G cell in the list counts) is untested on
      real data.
- [ ] Decide the site list. `results/tables/candidate_sites.csv` has 20 hexagons stratified
      by how many carriers claim 35/3. Check which are reachable, then record which ones
      each carrier's phone has visited.
- [ ] Repeat visits at different times of day and on different days (the proposal's
      temporal dimension). The site maps group repeat visits by hexagon and show the
      median; a per-site time series would be better.
- [ ] Ookla 2026 Q3 (Jul-Sep) is published and matches the September measurement better
      than Q2. Add `"2026Q3"` to the front of `OOKLA_QUARTERS` in `scripts/config.py`, then
      run `python scripts/download_data.py --steps ookla`.

## Method

- [ ] A 4G reading inside a 5G-claimed hexagon is scored as a miss. Record the phone model
      and plan for each session, so a network shortfall can be told apart from a handset
      or plan that cannot use 5G. The export has the model (`SM-G991U`); the plan is not
      in it.
- [ ] The export's cell list is one snapshot taken about 40 s *before* the first test,
      repeated for all three tests. Technology and signal strength (RSRP) describe the
      start of the session, not each test. Ask whether CellWatch can log cells during
      each test.
- [ ] `cell_connection` is 0 on every cell, so the converter treats the cell that has a
      `cell_id` as the serving cell. Confirm what the field means with the CellWatch team.
- [ ] Location accuracy is 66-100 m, a large fraction of a 350 m hexagon, so a point near
      a hexagon edge could belong to the neighbour. Flag sessions within the accuracy
      radius of a boundary.
- [ ] As we understand the BDC rules, FCC mobile challenges are judged on coarser
      resolution-8 hexagons with minimum test counts, not on single resolution-9 tests.
      Our per-test verdicts are not challenge outcomes: check the current FCC challenge
      documentation before using the word "fail" in the report.
- [ ] Ookla is not carrier-labelled. Use it for context only, never as a per-carrier test.

## Cleanup

- [x] Raw exports are gitignored (`measurements/raw/`): they contain the submitter's
      name, email and phone. The CSV made by the converter drops those fields.
- [x] Notebooks replaced by scripts; the old notebooks and files are in `archive/`
      (local only, not committed).
- [x] Setup instructions moved to `README.md` (environment in `./venv`).
- [ ] The data exists twice: `data/` (used by the scripts) and `~/abq_net_data` (an
      identical copy the old notebooks used, plus their old outputs). Delete
      `~/abq_net_data` once everyone is happy with the scripts, or set
      `ABQ_DATA_DIR=~/abq_net_data` in `.env` and delete `data/` instead.
