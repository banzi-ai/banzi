#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
exec python3 -B -X utf8 launch.py demo "$@"
