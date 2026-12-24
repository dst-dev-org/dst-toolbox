#!/bin/bash
# Build and test a local preview without installing anything globally.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
run="${1:?Supply a new absolute build directory}"
[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo "Requires macOS arm64" >&2; exit 2; }
[[ "$run" == /* && "$run" != *[[:space:],]* && ! -e "$run" && ! -L "$run" ]] || {
  echo "Use a new absolute build path without commas or whitespace" >&2
  exit 2
}
export CMAKE="${CMAKE:-cmake}"
"$CMAKE" --version
export SDKROOT="$(xcrun --show-sdk-path)"
mkdir "$run"
mkdir "$run/tmp" "$run/backend"
export MACOSX_DEPLOYMENT_TARGET=11.0 TMPDIR="$run/tmp" UV_CACHE_DIR="$run/cache"
export PYTHONDONTWRITEBYTECODE=1 PYINSTALLER_CONFIG_DIR="$run/pyinstaller"
uv venv --python "${PYTHON:-python3.13}" "$run/env"
python="$run/env/bin/python"
uv pip install --python "$python" --only-binary :all: --require-hashes -r "$here/requirements-macos.txt"

cd "$here/../.."
native/scml/build-macos.sh "$run"
scripts/ktech/build-macos.sh "$run"
(
  cd ../scripts/fullmoon-dst
  export RUSTFLAGS="--remap-path-prefix=$HOME=/builder"
  cargo build --release --locked --target-dir "$run/cargo"
  cp "$run/cargo/release/fullmoon-dst" "$run/backend/"
)
DST_TEST_BACKEND="$run/backend" "$python" -m unittest discover -s tests
"$python" scripts/package/bundle.py "$run" "$run/output"
"$python" scripts/package/verify.py "$run/output" "$run/verify"
