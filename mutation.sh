#!/bin/bash
# Slow pass: mutation-test burndown.py and flpt_watch.py with mutmut (config in
# setup.cfg). Results stay in the gitignored reports/ (reports/mutants holds
# mutmut's own state, so a re-run only retests functions that changed).
#   ./mutation.sh          incremental run, then the summary
#   ./mutation.sh --cold   delete the cached results first (for a baseline)
#
# Sandbox: no mutant may reach the live feed, the real state files or iCloud.
# The mutated copies run from reports/mutants, so __file__-relative paths
# (flpt_state.json, flpt_history.csv, flpt_failures) resolve there, not here.
# run_flpt_watch.sh is copied there too, for its tests (stub watcher, own HOME).
# HOME points at an empty temp dir, so WIDGET_PATH and report-error resolve
# under it; curl, afplay and osascript are stubbed on PATH to fail.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ] || ! cmp -s requirements-dev.txt .venv/requirements-dev.txt; then
  python3 -m venv .venv
  .venv/bin/pip install -q --disable-pip-version-check -r requirements-dev.txt
  cp requirements-dev.txt .venv/requirements-dev.txt
fi

[ "${1:-}" = "--cold" ] && rm -rf reports/mutants

sandbox="$(mktemp -d)"
trap 'rm -rf "$sandbox"' EXIT
mkdir -p "$sandbox/home" "$sandbox/bin" reports
for tool in curl afplay osascript; do
  printf '#!/bin/sh\necho "mutation sandbox: %s blocked" >&2\nexit 1\n' "$tool" \
    > "$sandbox/bin/$tool"
  chmod +x "$sandbox/bin/$tool"
done

venv="$PWD/.venv/bin"
export HOME="$sandbox/home" PATH="$sandbox/bin:$venv:/usr/bin:/bin"
export PYTHONDONTWRITEBYTECODE=1 NO_COLOR=1
# mutmut exits non-zero when anything survives; still print the summary.
"$venv/mutmut" run --max-children "${KLOD_JOBS:-6}" || true
"$venv/mutmut" results --all true > reports/mutmut-results.txt || true
"$venv/mutmut" export-cicd-stats >/dev/null || true
# Per-file counts: compare these and the survivor list, never the composite.
"$venv/python" - <<'PY' | tee reports/mutmut-summary.txt
import collections, pathlib
counts = collections.defaultdict(collections.Counter)
for line in pathlib.Path("reports/mutmut-results.txt").read_text().splitlines():
    name, sep, status = line.strip().rpartition(": ")
    if sep and "__mutmut_" in name:
        counts[name.split(".", 1)[0] + ".py"][status] += 1
for path, c in sorted(counts.items()):
    tested = c["killed"] + c["timeout"] + c["survived"] + c["no tests"]
    score = 100 * (c["killed"] + c["timeout"]) / tested if tested else 0
    print(f"{path}: {score:.1f}% of {tested}  " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))
PY
