#!/bin/sh
# MaAI has its own Torch dependencies. Keep them out of Annie's realtime process.
set -eu
cd "$(dirname "$0")/../.."
export UV_CACHE_DIR="$PWD/var/uv-cache" TMPDIR="$PWD/var/tmp"
export PYTHONPATH="$PWD/packages/annie-core/src:$PWD/packages/annie-adapters/src"
mkdir -p "$TMPDIR"
if [ -f /opt/homebrew/include/portaudio.h ]; then
  export CFLAGS="-I/opt/homebrew/include ${CFLAGS:-}" LDFLAGS="-L/opt/homebrew/lib ${LDFLAGS:-}"
fi
exec uv run --no-project --python 3.11 --with-requirements sidecars/annie-maai/requirements.txt \
  python -u sidecars/annie-maai/listen.py "$@"
