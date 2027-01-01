#!/bin/bash
# Run flpt_watch.py --once from launchd (or anywhere): picks a Python 3.10+
# and, where job-kit's job-wrapper is installed, adds a rotated log and an
# alert when no check has succeeded for 12 hours. Without it, it just runs the
# watcher and passes on its exit code.
#   FLPT_PYTHON=/path/to/python   use this interpreter instead of looking
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
wrapper="${HOME:-}/.local/lib/job-wrapper.sh"
wrapped=0

if [ -r "$wrapper" ]; then
  LOG="$HOME/Library/Logs/flpt-watch.log"
  # shellcheck disable=SC1090
  . "$wrapper"
  job_init flpt-watch "$LOG" 12h
  export FLPT_LOG_PATH="$LOG"   # the log flpt_watch.py names in its reports
  wrapped=1
fi

is_310() {
  "$1" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1
}

# launchd's PATH finds /usr/bin/python3, which is 3.9, so look in Homebrew first.
py=""
if [ -n "${FLPT_PYTHON:-}" ]; then
  if is_310 "$FLPT_PYTHON"; then py="$FLPT_PYTHON"; fi
else
  for candidate in /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    if is_310 "$candidate"; then py="$candidate"; break; fi
  done
fi
if [ -z "$py" ]; then
  # JOB_FAIL_REASON is what job-wrapper logs and reports.
  JOB_FAIL_REASON="no Python 3.10 or later found${FLPT_PYTHON:+ at FLPT_PYTHON ($FLPT_PYTHON)}"
  echo "run_flpt_watch.sh: $JOB_FAIL_REASON" >&2
  exit 1
fi

if [ "$wrapped" = 0 ]; then
  exec "$py" "$here/flpt_watch.py" --once
fi

# Not job_step: it would record a failure that flpt_watch.py has already
# counted (exit 75) and reports itself once there have been enough in a row.
rc=0
"$py" "$here/flpt_watch.py" --once >>"$LOG" 2>&1 || rc=$?

# Put the iPhone script on main into iCloud Drive if it isn't there already. A failure is
# reported on its own, so it can't hide or fail the run's real work.
sync="${SCRIPTABLE_SYNC:-$HOME/Developer/ops/bin/scriptable-sync.sh}"
sync_out="$("$sync" "$here" scriptable/citizenship.js Citizenship 2>&1)" ||
  job_report warning "iPhone widget script not deployed: $sync_out"
[ -z "$sync_out" ] || job_log "$sync_out"

case "$rc" in
  0) exit 0 ;;
  75) job_skip "check failed; flpt_watch.py counts and reports it" ;;
  *) exit "$rc" ;;
esac
