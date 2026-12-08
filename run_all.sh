#!/usr/bin/env bash
# Run the whole analysis: download the data, clean the CellWatch measurements,
# compare them with the FCC claims, and draw the coverage maps.
#
#   ./run_all.sh                  every step
#   ./run_all.sh --skip-download  reuse the data already on disk (no internet needed)
#
# Files already on disk are not downloaded again. The FCC files need FCC_BDC_USERNAME
# and FCC_BDC_HASH_VALUE in .env only if they are not on disk yet.
# Set PYTHON to use another interpreter (default: venv/bin/python).
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-venv/bin/python}"
if [ ! -x "$PY" ] && ! command -v "$PY" >/dev/null 2>&1; then
    echo "Python not found at $PY. Set it up first:"
    echo "  python3.12 -m venv venv && venv/bin/pip install -r requirements.txt"
    exit 1
fi

SKIP_DOWNLOAD=no
for arg in "$@"; do
    case "$arg" in
        --skip-download) SKIP_DOWNLOAD=yes ;;
        -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg (try --help)"; exit 1 ;;
    esac
done

step() {
    echo
    echo "==> $1"
    shift
    "$PY" "$@"
}

if [ "$SKIP_DOWNLOAD" = no ]; then
    step "1/7 Download FCC, Census, Ookla and tower data" scripts/download_data.py
else
    echo "==> 1/7 Download skipped (--skip-download)"
fi
step "2/7 What the FCC map claims in Albuquerque"   scripts/analyze_coverage.py

# The raw CellWatch files are not in the repository. Without them, steps 3-4 are
# skipped and the committed measurements/cellwatch_measurements.csv is used.
DIRS=$("$PY" -c 'import sys; sys.path.insert(0, "scripts"); import config as c
print(c.RAW / "cellwatch_screenshots"); print(c.CELLWATCH_RAW)')
SHOTS_DIR=$(echo "$DIRS" | sed -n 1p)
CELLWATCH_DIR=$(echo "$DIRS" | sed -n 2p)
has_csv() { compgen -G "$1/*.csv" >/dev/null; }

if has_csv "$SHOTS_DIR"; then
    step "3/7 Convert app screenshots to CSV rows"   scripts/screenshots_to_csv.py
else
    echo; echo "==> 3/7 Skipped: no screenshot files in $SHOTS_DIR"
fi
if has_csv "$CELLWATCH_DIR"; then
    step "4/7 Clean the CellWatch measurements"      scripts/clean_measurements.py
else
    echo; echo "==> 4/7 Skipped: no CellWatch files in $CELLWATCH_DIR;"
    echo "    using the committed measurements/cellwatch_measurements.csv"
fi
step "5/7 Compare each session with the FCC claim"   scripts/compare_measurements.py
step "6/7 Draw the coverage maps"                    scripts/make_maps.py
step "7/7 Draw the pipeline figure"                  scripts/draw_pipeline.py

echo
echo "Done. Cleaned data: measurements/   Tables: results/tables/   Figures: results/figures/"
