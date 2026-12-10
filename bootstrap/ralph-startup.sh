#!/bin/bash
# Bring the Ralph stack up after a login or reboot, and again every 10 minutes as a watchdog.
# Safe to run any time: every step skips what is already running. Installed by bootstrap/ralph_startup.py.
# Order: Colima -> Multica + Hindsight containers -> Multica host daemon -> the four Ralph scan jobs.
set -u
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/opt/homebrew/opt/python@3.14/libexec/bin:/usr/bin:/bin"
H="$HOME/.local/share/ralph-multica"
M="$H/bin/multica"
REPO="${RALPH_REPO:-$HOME/code/ralph-live-main}"
U="$(id -u)"
LOG="$HOME/.local/state/ralph-startup.log"
STATE="$HOME/.local/state"
mkdir -p "$STATE"
# Keep the log small: this also runs every 10 minutes as a watchdog.
[ -f "$LOG" ] && [ "$(stat -f%z "$LOG")" -gt 1048576 ] && mv "$LOG" "$LOG.1"
exec >>"$LOG" 2>&1
say() { echo "$(date '+%F %T') $*"; }

# Deliberate stop: `touch ~/.local/state/ralph-startup.paused` keeps the watchdog from restarting anything.
[ -e "$STATE/ralph-startup.paused" ] && { say "paused by $STATE/ralph-startup.paused; nothing started"; exit 0; }

# One run at a time (login run, watchdog runs, manual runs). A dead holder's lock is taken over.
LOCK="$STATE/ralph-startup.lock"
if ! mkdir "$LOCK" 2>/dev/null; then
  if kill -0 "$(cat "$LOCK/pid" 2>/dev/null)" 2>/dev/null; then say "another run is active; skipping"; exit 0; fi
  rm -rf "$LOCK"; mkdir "$LOCK" || exit 0
fi
echo $$ >"$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT

say "== ralph-startup begin"

# 1. Colima (the Docker runtime). Reuses the saved profile: 4 CPU, 8 GiB, 100 GB.
if colima status >/dev/null 2>&1; then say "colima: already running"; else say "colima: starting"; colima start || say "colima: start failed"; fi
for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
docker info >/dev/null 2>&1 || { say "docker never became ready; stopping"; exit 1; }

# 2. Multica stack and Hindsight memory (containers are unless-stopped; this makes sure and waits for health).
cd "$REPO" || { say "missing $REPO"; exit 1; }
docker compose --env-file "$H/stack.env" -f compose/multica.yaml up -d --wait --wait-timeout 240 && say "multica stack: healthy" || say "multica stack: FAILED"
python3 -m bootstrap.hindsight_setup start >/dev/null && say "hindsight: started" || say "hindsight: start FAILED"
for _ in $(seq 1 30); do curl -fsS -m 3 http://localhost:8081/healthz >/dev/null 2>&1 && break; sleep 2; done

# 3. Multica host daemon (needs the API up, so it comes after step 2).
if "$M" --profile ralph daemon status 2>&1 | grep -q "running"; then say "multica daemon: already running"
else say "multica daemon: starting"; "$M" --profile ralph daemon start || say "multica daemon: start FAILED"; fi

# 4. Ralph scan jobs. Loaded from the private setup dir (not LaunchAgents), as the Ralph docs require.
# The two PR jobs share a non-blocking lock, so review loads 7 minutes after maintenance if both are being loaded now.
load() {  # label plist
  if launchctl print "gui/$U/$1" >/dev/null 2>&1; then say "$1: already loaded"; return 1; fi
  launchctl enable "gui/$U/$1" && launchctl bootstrap "gui/$U" "$2" && launchctl kickstart "gui/$U/$1" && say "$1: loaded" || say "$1: load FAILED"
  return 0
}
load ai.ralph.gmail-code-intake "$H/correspondence-config/gmail.plist"
load ai.ralph.chat-code-intake "$H/correspondence-config/chat.plist"
if load ai.ralph.pr-maintenance-discovery "$H/pr-maintenance-discovery.plist"; then say "waiting 7 min to stagger review"; sleep 420; fi
load ai.ralph.pr-review-discovery "$H/pr-review-discovery.plist"

say "== ralph-startup done"
"$H/bin/ralph" status 2>&1 | cut -c1-120
