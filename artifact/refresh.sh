#!/bin/bash
# Regenerate the shared timeline page's data (burndown.py --json) into
# data.json.new and say whether it differs from the published data.json.
# Prints CHANGED (data.json.new left for publishing) or UNCHANGED (removed).
# On CHANGED it also writes the iPhone widget's cut of it (burndown.py
# --iphone) to widget-new/data.json, which the same task publishes to the
# "Citizenship Countdown" widget artifact and then moves to widget-data.json.
# The daily "citizenship-artifact" scheduled task runs this, publishes
# data.json.new only on CHANGED, and then moves it over data.json, so a failed
# publish is retried the next day.
set -euo pipefail
cd "$(dirname "$0")"
python3 ../burndown.py --json > data.json.new
if [ -f data.json ] && cmp -s data.json data.json.new; then
    rm data.json.new
    echo UNCHANGED
else
    mkdir -p widget-new
    python3 ../burndown.py --iphone > widget-new/data.json
    # No estimate for the cohort: nothing for the widget this time.
    if [ "$(cat widget-new/data.json)" = null ]; then rm widget-new/data.json; fi
    echo CHANGED
fi
