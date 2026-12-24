#!/bin/sh
# MediaPipe and OpenCV stay out of Annie's realtime process. Usage: start.sh --robot annie-b
set -eu
cd "$(dirname "$0")/../.."
export UV_CACHE_DIR="$PWD/var/uv-cache" TMPDIR="$PWD/var/tmp"
export PYTHONPATH="$PWD/packages/annie-core/src:$PWD/packages/annie-adapters/src"
mkdir -p "$TMPDIR"
exec uv run --no-project --python 3.11 --with-requirements sidecars/annie-user-face/requirements.txt \
  python -u sidecars/annie-user-face/watch.py "$@"
