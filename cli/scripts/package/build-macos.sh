#!/bin/bash
# Build and test a local preview without installing anything globally.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
if [[ $# -lt 1 || $# -gt 2 || ( $# == 2 && "$2" != --preflight-only ) ]]; then
  echo "Usage: build-macos.sh /absolute/new/run [--preflight-only]" >&2
  exit 2
fi
run="$1"
[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo "Requires macOS arm64" >&2; exit 2; }

directory_failed() {
  echo "preflight_directory_failed: $1" >&2
  exit 71
}

[[ "$run" == /* && "$run/" != */../* && "$run" != *[[:space:],]* && ! -e "$run" && ! -L "$run" ]] ||
  directory_failed "Use a new absolute build path without .. components, commas or whitespace"
# Permit the system-owned /tmp and /var aliases, never aliases inside them.
parent="$(dirname "$run")"
while [[ "$parent" != / ]]; do
  if [[ -L "$parent" ]]; then
    [[ ( "$parent" == /tmp || "$parent" == /var ) && "$(stat -f %u "$parent")" == 0 && "$(readlink "$parent")" == "private$parent" ]] ||
      directory_failed "Linked parent directory"
  fi
  parent="$(dirname "$parent")"
done
mkdir "$run" && mkdir "$run/tmp" || directory_failed "Cannot create run or tmp directory"
probe="$run/tmp/write-probe"
( set -C; printf '%s' writable > "$probe" ) &&
  [[ "$(cat "$probe")" == writable ]] && mv "$probe" "$probe.moved" && rm "$probe.moved" ||
  directory_failed "Cannot write, read, rename or remove a test file"

unset PYTHONHOME PYTHONPATH PYTHONOPTIMIZE PYTHONUSERBASE VIRTUAL_ENV
export MACOSX_DEPLOYMENT_TARGET=11.0 TMPDIR="$run/tmp" UV_CACHE_DIR="$run/cache"
export UV_NO_CONFIG=1 PYTHONDONTWRITEBYTECODE=1 PYINSTALLER_CONFIG_DIR="$run/pyinstaller"
uv="${UV:-uv}"
bootstrap="$run/bootstrap"
if [[ $# == 2 ]]; then bootstrap="$run/env"; fi
python="$bootstrap/bin/python"
"$uv" venv --python "${PYTHON:-python3.13}" "$bootstrap" &&
  "$python" -I -c '
import os, platform, sys
sys.exit(sys.version_info[:2] != (3, 13) or platform.machine() != "arm64"
         or not os.path.samefile(sys.prefix, sys.argv[1]))
' "$bootstrap" || {
    echo "preflight_uv_failed: Cannot create or launch the Python 3.13 arm64 environment" >&2
    exit 72
  }
if [[ $# == 2 ]]; then
  echo "preflight_ok: Kept the probe directory. Use a different new path for the full build."
  exit 0
fi

# Reserve 71/72 for preflight, even when a downstream tool exits with those codes.
trap 'exit 1' ERR
export CMAKE="${CMAKE:-cmake}"
"$CMAKE" --version
SDKROOT="$(xcrun --show-sdk-path)"
[[ -d "$SDKROOT" ]] || { echo "Invalid macOS SDK" >&2; exit 1; }
export SDKROOT
mkdir "$run/backend"
"$python" -I "$here/python_source.py" "$run"
"$uv" venv --python "$run/interpreter/python/bin/python3.13" "$run/env"
python="$run/env/bin/python"
"$uv" pip install --python "$python" --only-binary :all: --require-hashes -r "$here/requirements-macos.txt"

cd "$here/../.."
native/scml/build-macos.sh "$run"
scripts/ktech/build-macos.sh "$run"
"$python" scripts/package/build_fullmoon.py "$run"
"$python" scripts/ktech/check_atlas.py "$run"
DST_TEST_BACKEND="$run/backend" "$python" -m unittest discover -s tests
"$python" scripts/package/bundle.py "$run" "$run/output"
"$python" scripts/package/verify.py "$run/output" "$run/verify"
