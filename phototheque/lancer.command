#!/bin/sh
# macOS : double-clic. Linux : ./lancer.command
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 n'est pas installé : https://www.python.org/downloads/"
  exit 1
fi
if [ ! -f .venv/pret.txt ]; then
  echo "Première installation, une minute environ..."
  python3 -m venv .venv && .venv/bin/python -m pip install --quiet -r requirements.txt \
    && echo ok > .venv/pret.txt || { echo "L'installation a échoué, voir ci-dessus."; exit 1; }
fi
exec .venv/bin/python app.py
