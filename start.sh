#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -x .venv-native/bin/python ]; then
  exec .venv-native/bin/python scripts/bootstrap.py
fi
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
exec .venv/bin/python scripts/bootstrap.py
