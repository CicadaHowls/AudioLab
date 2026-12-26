#!/usr/bin/env bash
# AudioLab Linux upgrade helper.
#
# Pulls the latest commit (fast-forward only), refreshes the virtualenv when
# dependencies changed, runs the test suite, and restarts the running AudioLab
# UI with a clean desktop-session environment. It never uses sudo, never stops
# the AudioLab EQ engine (systemd user service), and never discards local work.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="$ROOT/.venv"
PY="$VENV/bin/python"
PIP="$VENV/bin/pip"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/audiolab"
LOG="$STATE_DIR/ui.log"
PYPROJECT_STAMP="$VENV/.audiolab-pyproject.sha256"

DRY_RUN=0
DO_PULL=1
DO_TESTS=1
DO_RESTART=1
FORCE_INSTALL=0

usage() {
    cat <<EOF
Usage: scripts/upgrade_audiolab.sh [options]

Upgrade AudioLab on Linux: git pull --ff-only, refresh the virtualenv when
pyproject.toml changed, run the test suite, then restart the running UI.
The EQ engine (systemd user service audiolab-eq.service) is left untouched.

Options:
  --dry-run       Show what would happen without changing anything
  --skip-pull     Do not run git pull (use the current checkout)
  --skip-tests    Skip the test suite before restarting
  --no-restart    Do not restart the AudioLab UI
  --install       Reinstall dependencies even if pyproject.toml is unchanged
  -h, --help      Show this help

The restart reuses DISPLAY / WAYLAND_DISPLAY / XDG_RUNTIME_DIR /
DBUS_SESSION_BUS_ADDRESS from your desktop session. UI log: $LOG
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --skip-pull) DO_PULL=0 ;;
        --skip-tests) DO_TESTS=0 ;;
        --no-restart) DO_RESTART=0 ;;
        --install) FORCE_INSTALL=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

say() { printf '%s\n' "$*"; }
run() {
    if [ "$DRY_RUN" -eq 1 ]; then
        printf '[dry-run] %s\n' "$*"
    else
        "$@"
    fi
}
ui_pids() {
    # Match only the exact interpreter invocation (anchored), never a shell or
    # editor whose command line merely contains the same words.
    pgrep -f -- "^${PY} -m audiolab$" | grep -vx -e "$$" -e "$PPID" || true
}

# 1. Update the checkout (only when clean; never touch local work).
if [ "$DO_PULL" -eq 1 ]; then
    if ! git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        say "Not a git checkout; skipping update."
    elif [ -n "$(git -C "$ROOT" status --porcelain)" ]; then
        say "Working tree has uncommitted changes; refusing to pull."
        say "Commit or stash them first, or rerun with --skip-pull."
        exit 1
    elif ! git -C "$ROOT" remote get-url origin >/dev/null 2>&1; then
        say "No 'origin' remote configured; skipping update."
    else
        say "Before: $(git -C "$ROOT" log --oneline -1)"
        if [ "$DRY_RUN" -eq 1 ]; then
            say "[dry-run] git -C $ROOT pull --ff-only"
        else
            if ! git -C "$ROOT" pull --ff-only; then
                say "git pull --ff-only failed (diverged history or network problem); nothing was restarted."
                exit 1
            fi
            say "After:  $(git -C "$ROOT" log --oneline -1)"
        fi
    fi
else
    say "Skipping git pull (--skip-pull)."
fi

# 2. Virtualenv and dependencies.
NEED_INSTALL=0
if [ ! -x "$PY" ]; then
    say "Creating virtualenv at $VENV"
    run python3 -m venv "$VENV"
    NEED_INSTALL=1
fi
NEW_STAMP=""
if command -v sha256sum >/dev/null 2>&1; then
    NEW_STAMP="$(sha256sum "$ROOT/pyproject.toml" | awk '{print $1}')"
fi
if [ "$FORCE_INSTALL" -eq 1 ] || [ -z "$NEW_STAMP" ]; then
    NEED_INSTALL=1
elif [ -f "$PYPROJECT_STAMP" ] \
        && [ "$(cat "$PYPROJECT_STAMP" 2>/dev/null || true)" != "$NEW_STAMP" ]; then
    NEED_INSTALL=1
fi
# A venv without a stamp (first run of this script) is only reinstalled when
# the packages cannot be imported; otherwise just record the current hash.
if [ "$NEED_INSTALL" -eq 0 ] && [ -x "$PY" ]; then
    if ! PYTHONPATH="$ROOT/src" "$PY" -c "import PySide6, numpy, audiolab.ui.main_window" \
            >/dev/null 2>&1; then
        NEED_INSTALL=1
    fi
fi
if [ "$NEED_INSTALL" -eq 1 ]; then
    say "Installing/updating dependencies in $VENV..."
    run "$PIP" install -q -e "$ROOT[dev]"
else
    say "Dependencies are up to date."
fi
if [ "$DRY_RUN" -eq 0 ] && [ -n "$NEW_STAMP" ]; then
    printf '%s\n' "$NEW_STAMP" >"$PYPROJECT_STAMP"
fi

# 3. Test before touching the running app.
if [ "$DO_TESTS" -eq 1 ]; then
    say "Running tests (offscreen)..."
    if [ "$DRY_RUN" -eq 1 ]; then
        say "[dry-run] env -u XDG_CONFIG_HOME -u XDG_DATA_HOME -u XDG_CACHE_HOME QT_QPA_PLATFORM=offscreen PYTHONPATH=$ROOT/src $PY -m pytest -q"
    elif ! env -u XDG_CONFIG_HOME -u XDG_DATA_HOME -u XDG_CACHE_HOME \
            QT_QPA_PLATFORM=offscreen PYTHONPATH="$ROOT/src" \
            "$PY" -m pytest -q; then
        say "Tests failed; AudioLab UI was not restarted."
        exit 1
    fi
else
    say "Skipping tests (--skip-tests)."
fi

# 4. Restart the running UI (only if it is already running).
if [ "$DO_RESTART" -eq 0 ]; then
    say "Skipping UI restart (--no-restart)."
    exit 0
fi
PIDS="$(ui_pids)"
if [ -z "$PIDS" ]; then
    say "AudioLab UI is not running; nothing to restart."
    say "Start it with: PYTHONPATH=$ROOT/src $PY -m audiolab"
    exit 0
fi
say "Restarting AudioLab UI (PID(s): $PIDS)"
if [ "$DRY_RUN" -eq 1 ]; then
    say "[dry-run] stop those PIDs, then relaunch with a clean session environment (log: $LOG)"
    say "[dry-run] the EQ engine (audiolab-eq.service) is not touched"
    exit 0
fi
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    say "No graphical session detected (DISPLAY / WAYLAND_DISPLAY are unset)."
    say "Run this from your desktop session, or pass --no-restart."
    exit 1
fi

mkdir -p "$STATE_DIR"
for pid in $PIDS; do
    kill -TERM "$pid" 2>/dev/null || true
done
for _ in 1 2 3 4 5 6; do
    alive=0
    for pid in $PIDS; do
        if kill -0 "$pid" 2>/dev/null; then
            alive=1
        fi
    done
    [ "$alive" -eq 0 ] && break
    sleep 1
done
for pid in $PIDS; do
    if kill -0 "$pid" 2>/dev/null; then
        kill -KILL "$pid" 2>/dev/null || true
    fi
done

RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
DBUS_VALUE="${DBUS_SESSION_BUS_ADDRESS:-unix:path=$RUNTIME_DIR/bus}"
setsid env -u XDG_CONFIG_HOME -u XDG_DATA_HOME -u XDG_CACHE_HOME \
    DISPLAY="${DISPLAY:-:0}" WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-1}" \
    XDG_RUNTIME_DIR="$RUNTIME_DIR" DBUS_SESSION_BUS_ADDRESS="$DBUS_VALUE" \
    PYTHONPATH="$ROOT/src" nohup "$PY" -m audiolab >>"$LOG" 2>&1 </dev/null &
sleep 3
NEW_PID="$(ui_pids | head -n 1)"
if [ -n "$NEW_PID" ]; then
    say "AudioLab UI restarted (PID $NEW_PID). Log: $LOG"
else
    say "AudioLab UI did not stay running; check $LOG"
    exit 1
fi
say "EQ engine was not touched (systemd user service audiolab-eq.service)."
