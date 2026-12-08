#!/usr/bin/env sh
set -eu

ROOT="${PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
DATA="${PLUGIN_DATA:-${AGY_PYTHON_REPL_DATA:-${HOME:?}/.gemini/antigravity/plugin_data/repl}}"
VENV="$DATA/venv"

UV="$(command -v uv || true)"
if [ -z "$UV" ]; then
  # Desktop clients can launch with the system PATH, even when uv is installed for the user.
  for candidate in "${XDG_BIN_HOME:-$HOME/.local/bin}/uv" "${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims/uv" /opt/homebrew/bin/uv /usr/local/bin/uv; do
    if [ -x "$candidate" ]; then
      UV="$candidate"
      export PATH="${candidate%/*}:$PATH"
      break
    fi
  done
fi
if [ -z "$UV" ]; then
  echo "agy-python-repl requires uv. Install uv in your user bin directory, or add it to Antigravity's PATH." >&2
  exit 127
fi

export AGY_REPL_PROJECT_ROOT="$ROOT"
export AGY_REPL_DATA_DIR="$DATA"
export AGY_REPL_VENV="$VENV"
export AGY_REPL_UV="$UV"
export AGY_REPL_PYTHON_VERSION="3.14"

if ! UV_PROJECT_ENVIRONMENT="$VENV" "$UV" sync --quiet --frozen --inexact --no-install-project --project "$ROOT" --python 3.14 >&2; then
  if [ ! -x "$VENV/bin/python" ]; then
    echo "agy-python-repl: initial uv sync failed and $VENV/bin/python is missing." >&2
    exit 1
  fi
  echo "agy-python-repl: initial uv sync failed; continuing with existing venv (proxy will retry on demand)." >&2
fi
AGY_PYTHON_REPL_CONSTRAINTS="$("$UV" export --quiet --frozen --offline --project "$ROOT" --no-emit-project --no-hashes --no-header --no-annotate 2>/dev/null || true)"
export AGY_PYTHON_REPL_CONSTRAINTS
# A leading separator records that PYTHONPATH was set, including when its value was empty.
export _AGY_CALLER_PYTHONPATH="${PYTHONPATH+:$PYTHONPATH}"
PLUGIN_DATA="$DATA" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$ROOT/src" exec "$VENV/bin/python" -m agy_python_repl.proxy "$@"
