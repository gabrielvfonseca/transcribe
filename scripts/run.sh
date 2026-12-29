#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

if [ ! -d ".venv" ]; then
  echo "Criando ambiente virtual..."
  python3 -m venv .venv
  source .venv/bin/activate
  pip install --upgrade pip
  pip install -r requirements.txt
else
  source .venv/bin/activate
fi

echo ""
echo "A abrir Transcribe em http://127.0.0.1:8787"
echo "(Prima Ctrl+C para parar)"
echo ""

# Open browser (macOS)
if command -v open >/dev/null 2>&1; then
  (sleep 1; open "http://127.0.0.1:8787") >/dev/null 2>&1 &
fi

python app.py
