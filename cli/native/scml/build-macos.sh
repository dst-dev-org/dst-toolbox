#!/bin/bash
# Prepare a private source tree. Never patch the checkout or the source cache.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
run="${1:?Use scripts/package/build-macos.sh}"
mkdir "$run/sampler"
"$run/env/bin/python" "$here/fetch.py" "$run/sampler/upstream"
"$CMAKE" -S "$here" -B "$run/scml-build" -DDST_SCML_UPSTREAM="$run/sampler/upstream" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES=arm64 -DPython3_EXECUTABLE="$run/env/bin/python"
"$CMAKE" --build "$run/scml-build" -j8
cp "$run/scml-build/klei-scml-stage" "$run/backend/"
