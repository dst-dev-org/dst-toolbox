#!/bin/bash
# Local development build. No system installs and no distribution bundle.
set -euo pipefail
[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo "Requires macOS arm64" >&2; exit 2; }
here="$(cd "$(dirname "$0")" && pwd)"
RUN="${1:?Run scripts/package/build-macos.sh first}"
CMAKE="${CMAKE:-cmake}"
cd "$RUN"
test -x env/bin/python
mkdir src tools

fetch_source() {
  local name="$1" url="$2" digest="$3"
  if [[ -n "${DST_SOURCE_CACHE:-}" ]]; then
    cp "$DST_SOURCE_CACHE/$name.tar.gz" "$name.tar.gz"
  else
    curl --fail --location --retry 2 --max-time 180 "https://codeload.github.com/$url" -o "$name.tar.gz"
  fi
  echo "$digest  $name.tar.gz" | shasum -a 256 -c -
  mkdir "src/$name"
  tar -xzf "$name.tar.gz" --strip-components 1 -C "src/$name"
}

fetch_source ktools dstmodders/ktools/tar.gz/8025732bab62eb7f63d3693608a0bd21c1c6216f \
  78b5d52033596816486e5a9ca888851e341052eec2750423db6c87bc24b7b2a5
fetch_source libpng pnggroup/libpng/tar.gz/refs/tags/v1.6.56 \
  41d74ffe235cb7e8bab40bcad2167f7bb25edbf2231dcfff57ccf4305dc0bfae
fetch_source ImageMagick ImageMagick/ImageMagick/tar.gz/refs/tags/7.1.2-18 \
  2db8a1f9bac19831c76574e4fd514ecb80a71a49911ee5dc8c1f3fb6d9d550df
env/bin/python -B "$here/../package/apply_patch.py" src/ktools "$here/exact-mips.patch" "$here/low-alpha.patch"

export P="$RUN/tools"
export PATH="$RUN/env/bin:$P/bin:$PATH"
export PKG_CONFIG_PATH="$P/lib/pkgconfig"
export CFLAGS="-O2 -ffile-prefix-map=$RUN=macbuild"
export CXXFLAGS="$CFLAGS"
export CPPFLAGS="-I$P/include"

export LDFLAGS="-L$P/lib"
(cd src/libpng; ./configure --prefix="$P" --disable-shared --enable-static && make -j8 && make install) > png.log 2>&1
cat > "$PKG_CONFIG_PATH/zlib.pc" <<EOF
Name: zlib
Description: macOS SDK zlib
Version: $(awk '/^#define ZLIB_VERSION / {gsub(/"/, "", $3); print $3}' "$SDKROOT/usr/include/zlib.h")
Libs: -lz
EOF
pkg-config --modversion zlib libpng
# Keep the build machine's config paths out of the statically linked executables.
(cd src/ImageMagick; ./configure --prefix=/dst-toolbox --enable-zero-configuration --disable-shared --enable-static --disable-dependency-tracking \
    --disable-openmp --disable-opencl --disable-docs --without-modules --without-perl --without-x \
    --with-quantum-depth=16 --enable-hdri --with-png --with-zlib --with-magick-plus-plus \
    --without-{jpeg,bzlib,lzma,zstd,xml,tiff,webp,heic,raw,openjp2,lcms,pango,fontconfig,freetype,djvu,jbig,openexr,fftw,gslib,gvc,lqr,raqm,rsvg,wmf,jxl,zip} && make -j8 && make install DESTDIR="$RUN/stage") > magick.log 2>&1
cp -R stage/dst-toolbox/. "$P/"
grep -E 'PNG +--with-png=yes[[:space:]]+yes' magick.log
"$CMAKE" -S src/ktools -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS="$CXXFLAGS -I$P/include/ImageMagick-7" \
  "-DCMAKE_PROJECT_ktools_INCLUDE=$here/link-maps.cmake" \
  -DImageMagick_MagickCore_INCLUDE_DIR="$P/include/ImageMagick-7" -DImageMagick_MagickWand_INCLUDE_DIR="$P/include/ImageMagick-7" \
  -DImageMagick_Magick++_INCLUDE_DIR="$P/include/ImageMagick-7" -DCMAKE_OSX_ARCHITECTURES=arm64 -DDISABLE_CPU_EXTENSIONS=ON \
  -DBUNDLED_DEPENDENCIES=OFF -DBUILD_SQUISH_WITH_OPENMP=OFF -DBUILD_SQUISH_WITH_SSE2=OFF \
  -DBUILD_SQUISH_WITH_ALTIVEC=OFF -DCMAKE_PREFIX_PATH="$P" -DCMAKE_DISABLE_FIND_PACKAGE_LibZip=ON \
  "-DImageMagick_Magick++_LIBRARY=$P/lib/libMagick++-7.Q16HDRI.a" \
  "-DImageMagick_MagickWand_LIBRARY=$P/lib/libMagickWand-7.Q16HDRI.a" \
  "-DImageMagick_MagickCore_LIBRARY=$P/lib/libMagickCore-7.Q16HDRI.a" \
  "-DCMAKE_CXX_STANDARD_LIBRARIES=$P/lib/libpng16.a -lz -lm" > configure.log 2>&1
"$CMAKE" --build build --target ktech krane -j8 > build.log 2>&1
cp build/ktech build/krane backend/
file backend/*
otool -L backend/*
env/bin/python -B "$here/check_mips.py" backend/ktech
