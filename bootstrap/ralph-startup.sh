#!/bin/bash
# Bring the Ralph stack up after a login or reboot, and again every 10 minutes as a watchdog.
# Installed by bootstrap/ralph_startup.py, which sets RALPH_REPO and PATH.
# Order: Colima -> Multica + Hindsight containers -> Multica host daemon -> the four Ralph scan jobs.
# Safe to run any time: a step that is healthy is left alone, and nothing is recreated.
set -u
export PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin"
H="$HOME/.local/share/ralph-multica"
M="$H/bin/multica"
REPO="${RALPH_REPO:?RALPH_REPO must point at the checkout the Compose stack was created from}"
U="$(id -u)"
STATE="$HOME/.local/state"
LOG="$STATE/ralph-startup.log"
mkdir -p "$STATE"
say() { echo "$(date '+%F %T') $*"; }

# Deliberate stop: `touch ~/.local/state/ralph-startup.paused` keeps the watchdog from restarting anything.
[ -e "$STATE/ralph-startup.paused" ] && exit 0

# One run at a time. shlock takes over a lock whose holder is gone, including after a reboot.
/usr/bin/shlock -f "$STATE/ralph-startup.lock" -p $$ || exit 0
trap 'rm -f "$STATE/ralph-startup.lock"' EXIT

[ -f "$LOG" ] && [ "$(stat -f%z "$LOG")" -gt 1048576 ] && mv "$LOG" "$LOG.1"
exec >>"$LOG" 2>&1
say "== ralph-startup begin"

# 1. Colima (the Docker runtime). Reuses its saved profile.
if colima status >/dev/null 2>&1; then say "colima: already running"; else say "colima: starting"; colima start || say "colima: start failed"; fi
for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
docker info >/dev/null 2>&1 || { say "docker never became ready; stopping"; exit 1; }

# 2. Multica stack and Hindsight memory. --no-recreate: a changed Compose file or image pin is applied by hand,
# never by the watchdog in the middle of a run. Hindsight is only started if its check fails, because a failed
# start stops it.
cd "$REPO" || { say "missing $REPO"; exit 1; }
docker compose --env-file "$H/stack.env" -f compose/multica.yaml up -d --no-recreate --wait --wait-timeout 240 && say "multica stack: healthy" || say "multica stack: FAILED"
if python3 -m bootstrap.hindsight_setup check >/dev/null 2>&1; then say "hindsight: healthy"
else python3 -m bootstrap.hindsight_setup start >/dev/null && say "hindsight: started" || say "hindsight: start FAILED"; fi

# 3. Multica host daemon (needs the API up, so it comes after step 2). `status` prints "... is not running." when stopped.
if "$M" --profile ralph daemon status 2>&1 | grep -qE '\]:[[:space:]]+running'; then say "multica daemon: already running"
else say "multica daemon: starting"; "$M" --profile ralph daemon start || say "multica daemon: start FAILED"; fi

# 4. Ralph scan jobs, loaded from the private setup dir. Each plist has RunAtLoad, so loading also runs it once.
# A job that is `launchctl disable`d is left alone: to stop one job, bootout and disable it.
load() {  # label plist
  if launchctl print "gui/$U/$1" >/dev/null 2>&1; then say "$1: already loaded"; return; fi
  if launchctl print-disabled "gui/$U" 2>/dev/null | grep -q "\"$1\" => disabled"; then say "$1: disabled; skipped"; return; fi
  launchctl bootstrap "gui/$U" "$2" && say "$1: loaded" || say "$1: load FAILED"
}
load ai.ralph.gmail-code-intake "$H/correspondence-config/gmail.plist"
load ai.ralph.chat-code-intake "$H/correspondence-config/chat.plist"
load ai.ralph.pr-maintenance-discovery "$H/pr-maintenance-discovery.plist"
load ai.ralph.pr-review-discovery "$H/pr-review-discovery.plist"

say "== ralph-startup done"
"$H/bin/ralph" status 2>&1 | cut -c1-120
