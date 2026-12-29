#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

keep_open() {
  echo ""
  read -n 1 -s -r -p "Prima qualquer tecla para fechar..."
  echo ""
}
trap keep_open EXIT

echo "==================================="
echo "  Transcribe"
echo "==================================="
echo ""

# Check python
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 não foi encontrado."
  echo "Instale o Python 3 e tente novamente."
  exit 1
fi

# Create venv + install on first run
if [ ! -d ".venv" ]; then
  echo "Primeira utilização: a preparar a app (pode demorar alguns minutos)..."
  python3 -m venv .venv
  source .venv/bin/activate
  python -m pip install --upgrade pip >/dev/null
  pip install -r requirements.txt
  echo ""
  echo "Preparação concluída."
  echo ""
else
  source .venv/bin/activate
fi

# Start server and open browser
echo "A abrir a app no navegador..."
echo "Endereço: http://127.0.0.1:8787"
echo ""
echo "Para fechar a app: volte a esta janela e prima Ctrl+C."
echo ""

# Open browser after a short delay
( sleep 2 && open "http://127.0.0.1:8787" ) >/dev/null 2>&1 &

python -m transcribe.app
