#!/usr/bin/env bash
set -euo pipefail
# Installs and enables the AudioLab KWin focus bridge script.
# SAFE BY DEFAULT: dry-run unless --apply.

APPLY=0
for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    -h|--help) echo "Usage: bash scripts/install_audiolab_focus_kwin.sh [--apply]"; exit 0 ;;
    *) echo "Unknown arg: $arg" >&2; exit 2 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname "$SCRIPT_DIR")"
SRC="$REPO_DIR/config/kwin/audiolab-focus"
DEST="$HOME/.local/share/kwin/scripts/audiolab-focus"
PLUGIN_ID="audiolab-focus"

if [[ ! -f "$SRC/metadata.json" || ! -f "$SRC/contents/code/main.js" ]]; then
  echo "Missing focus bridge script files under $SRC" >&2
  exit 1
fi

echo "This will install the KWin script to $DEST and enable '$PLUGIN_ID' in kwinrc."
if [[ "$APPLY" -ne 1 ]]; then
  echo "Dry-run. Re-run with --apply to execute."
  exit 0
fi

mkdir -p "$DEST/contents/code"
cp "$SRC/metadata.json" "$DEST/metadata.json"
cp "$SRC/contents/code/main.js" "$DEST/contents/code/main.js"
if command -v kwriteconfig6 >/dev/null 2>&1; then
  kwriteconfig6 --file "$HOME/.config/kwinrc" --group Plugins --key "${PLUGIN_ID}Enabled" true
fi
gdbus call --session --dest org.kde.KWin --object-path /KWin --method org.kde.KWin.reconfigure >/dev/null 2>&1 || true

echo "Installed. Verify with:"
echo "  busctl --user call org.kde.KWin /Scripting org.kde.kwin.Scripting isScriptLoaded s $PLUGIN_ID"
echo "  cat ~/.config/AudioLab/focus.json"
