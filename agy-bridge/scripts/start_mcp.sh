#!/usr/bin/env sh
set -eu

ROOT="${PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
DATA="${PLUGIN_DATA:-${AGY_MONITOR_DATA:-${AGY_BRIDGE_DATA:-${HOME:?}/.gemini/antigravity/plugin_data/agy-bridge}}}"
VENV="$DATA/venv"

UV="$(command -v uv || true)"
if [ -z "$UV" ]; then
  for candidate in "${XDG_BIN_HOME:-$HOME/.local/bin}/uv" "${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims/uv" /opt/homebrew/bin/uv /usr/local/bin/uv; do
    if [ -x "$candidate" ]; then
      UV="$candidate"
      export PATH="${candidate%/*}:$PATH"
      break
    fi
  done
fi
if [ -z "$UV" ]; then
  echo "agy-bridge requires uv. Install uv in your user bin directory, or add it to Antigravity's PATH." >&2
  exit 127
fi

if ! UV_PROJECT_ENVIRONMENT="$VENV" "$UV" sync --quiet --frozen --inexact --no-install-project --project "$ROOT" --python 3.14 >&2; then
  if [ ! -x "$VENV/bin/python" ]; then
    echo "agy-bridge: initial uv sync failed and $VENV/bin/python is missing." >&2
    exit 1
  fi
  echo "agy-bridge: initial uv sync failed; continuing with existing venv." >&2
fi
PLUGIN_DATA="$DATA" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$ROOT/src" exec "$VENV/bin/python" -m agy_bridge.server "$@"
