#!/bin/bash
# Regenerate the shared timeline page's data (burndown.py --json) into
# data.json.new and say what needs publishing:
#   CHANGED    the page's data differs from the published data.json
#              (data.json.new left for publishing), and the widget's with it
#   WIDGET     the page is up to date, but an earlier run left the iPhone
#              widget's data unpublished
#   UNCHANGED  nothing to publish
# On CHANGED and WIDGET the iPhone widget's cut (burndown.py --iphone) is in
# widget-new/data.json, unless the cohort has no estimate.
# The daily "citizenship-artifact" scheduled task runs this, publishes each
# file, and moves it into place (data.json, widget-data.json) only once its
# publish succeeded. A file still waiting is what makes the next run retry it.
set -euo pipefail
cd "$(dirname "$0")"
pending=widget-new/data.json

write_widget() {
    mkdir -p widget-new
    python3 ../burndown.py --iphone > widget-new/data.json.tmp
    # No estimate for the cohort: nothing for the widget this time.
    if [ "$(cat widget-new/data.json.tmp)" = null ]; then
        rm -f widget-new/data.json.tmp "$pending"
    else
        mv widget-new/data.json.tmp "$pending"
    fi
}

python3 ../burndown.py --json > data.json.new
if ! [ -f data.json ] || ! cmp -s data.json data.json.new; then
    write_widget
    echo CHANGED
    exit
fi
rm data.json.new
# Written again rather than sent as it was: the figures may have moved since.
if [ -e "$pending" ]; then write_widget; fi
if [ -e "$pending" ]; then echo WIDGET; else echo UNCHANGED; fi
