#!/bin/bash
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 "$ROOT/scripts/lib/bandwidth_infra.py" --destroy "$@"
