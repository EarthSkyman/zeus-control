#!/bin/sh
set -eu
exec python3 -IBS "$(dirname "$0")/control.py" "$@"
