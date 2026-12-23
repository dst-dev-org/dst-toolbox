#!/bin/bash
# Prepare a private source tree. Never patch the checkout or the source cache.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
run="${1:?Use scripts/package/build-macos.sh}"
mkdir "$run/sampler"
cd "$run/sampler"
cp "$here"/{stage.cpp,CMakeLists.txt,sampler.patch,bbox-control.patch} .
"$run/env/bin/python" "$here/fetch.py" "$PWD/upstream"
shasum -a 256 -c "$here/upstream.sha256"
patch -f -F 0 -p1 < "$here/animation.patch"
"$CMAKE" -S . -B "$run/scml-build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES=arm64
"$CMAKE" --build "$run/scml-build" -j8
cp "$run/scml-build/klei-scml-stage" "$run/backend/"
