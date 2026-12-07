#!/bin/sh
# Run film-capture.py with the Giv widget library on the search paths.
GIV_DIR=${GIV_DIR:-/home/dov/github/giv-widgets}
export GI_TYPELIB_PATH="$GIV_DIR${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
export LD_LIBRARY_PATH="$GIV_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
cd "$(dirname "$0")" || exit 1
exec python film-capture.py "$@"
