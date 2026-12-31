#!/usr/bin/env bash
# SkillOS installer: creates an isolated virtualenv and links the `skillos` command into ~/.local/bin.
#   curl -fsSL https://raw.githubusercontent.com/tejasing-st/SkillOS/main/scripts/install.sh | bash
# Env overrides: SKILLOS_INSTALL_DIR, SKILLOS_BIN_DIR, SKILLOS_SOURCE (pip requirement or local path)
set -euo pipefail

INSTALL_DIR="${SKILLOS_INSTALL_DIR:-$HOME/.local/share/skillos}"
BIN_DIR="${SKILLOS_BIN_DIR:-$HOME/.local/bin}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [[ -n "${SKILLOS_SOURCE:-}" ]]; then
  SOURCE="$SKILLOS_SOURCE"
elif [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/../pyproject.toml" ]]; then
  SOURCE="$(cd "$SCRIPT_DIR/.." && pwd)"            # running from a clone
else
  SOURCE="git+https://github.com/tejasing-st/SkillOS.git"
fi

PY=""
for cand in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$(command -v "$cand")"; break
  fi
done
if [[ -z "$PY" ]]; then
  echo "error: SkillOS needs Python 3.10+ (e.g. 'brew install python@3.12' or https://www.python.org/downloads/)" >&2
  exit 1
fi
if ! "$PY" -c 'import sqlite3; sqlite3.connect(":memory:").enable_load_extension(True)' 2>/dev/null; then
  echo "warning: $PY cannot load SQLite extensions; SkillOS will fall back to numpy vector search." >&2
fi

echo "==> Using $PY ($("$PY" --version 2>&1))"
echo "==> Creating virtualenv in $INSTALL_DIR"
"$PY" -m venv "$INSTALL_DIR"
"$INSTALL_DIR/bin/python" -m pip install --quiet --upgrade pip
echo "==> Installing SkillOS from $SOURCE (first install downloads PyTorch; this can take a few minutes)"
"$INSTALL_DIR/bin/python" -m pip install --quiet --upgrade "$SOURCE"

mkdir -p "$BIN_DIR"
ln -sf "$INSTALL_DIR/bin/skillos" "$BIN_DIR/skillos"
echo "==> Linked $BIN_DIR/skillos"

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "note: add $BIN_DIR to your PATH, e.g.  echo 'export PATH=\"$BIN_DIR:\$PATH\"' >> ~/.zshrc" ;;
esac
echo
echo "Done. Next:  skillos init  &&  skillos search \"review code for security issues\""
