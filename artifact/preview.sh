#!/bin/bash
# Serve the timeline page locally with fresh data, without touching the
# published data.json: copies index.html and burndown.py --json into a temp
# folder and serves it at http://localhost:${PORT:-8000} (the page fetch()es
# data.json, which file:// URLs block). Re-run after editing index.html.
set -euo pipefail
cd "$(dirname "$0")"
dir=$(mktemp -d)
cp index.html "$dir/"
python3 ../burndown.py --json > "$dir/data.json"
exec python3 -m http.server "${PORT:-8000}" -d "$dir"
