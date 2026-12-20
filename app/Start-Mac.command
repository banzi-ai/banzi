#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
python3 -c 'import sys; assert sys.version_info >= (3,12), "Python 3.12+ required"'
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install --disable-pip-version-check -r requirements-macos.txt
exec .venv/bin/python -B -X utf8 launch.py setup "$@"
