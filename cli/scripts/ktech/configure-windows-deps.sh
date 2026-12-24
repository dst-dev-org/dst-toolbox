set -euo pipefail
# Run one autotools configure step for the Windows native dependencies.
# Usage: configure-windows-deps.sh zlib|libpng|imagemagick ROOT MINGW_ROOT
stage="${1:?stage}"; root="${2:?ROOT}"; mingw="${3:?MINGW_ROOT}"
# Keep native drive paths for MinGW makefiles, but not in Bash's colon-separated PATH.
msys_root="$(cygpath -u "$root")"
msys_mingw="$(cygpath -u "$mingw")"
export PATH="$msys_mingw/bin:$msys_root/bin:$msys_root/env/Scripts:$PATH"
export CFLAGS="-O2 -ffile-prefix-map=$root=winbuild" CXXFLAGS="-O2 -ffile-prefix-map=$root=winbuild"
export CC="$mingw/bin/gcc.exe" CXX="$mingw/bin/g++.exe"
export AR="$mingw/bin/ar.exe" RANLIB="$mingw/bin/ranlib.exe"
export TMP="$root/tmp" TEMP="$root/tmp" TMPDIR="$root/tmp"
export PKG_CONFIG_PATH="$root/tools/lib/pkgconfig" PKG_CONFIG_LIBDIR="$root/tools/lib/pkgconfig"
case "$stage" in
  zlib)
    cd "$root/src/zlib"
    ./configure --prefix="$root/tools" --static > "$root/logs/zlib-configure.log" 2>&1
    ;;
  libpng)
    cd "$root/src/libpng"
    export MAKE=mingw32-make
    export CPPFLAGS="-I$root/tools/include" LDFLAGS="-L$root/tools/lib"
    ./configure --disable-dependency-tracking --prefix="$root/tools" --enable-static --disable-shared --with-zlib-prefix="$root/tools" > "$root/logs/libpng-configure.log" 2>&1
    ;;
  imagemagick)
    cd "$root/src/ImageMagick"
    export CPPFLAGS="-I$root/tools/include -I$root/tools/include/libpng16" LDFLAGS="-L$root/tools/lib"
    ./configure --prefix=/dst-toolbox --enable-zero-configuration --disable-shared --enable-static --disable-dependency-tracking \
      --disable-openmp --disable-opencl --disable-docs --without-modules --without-perl --without-x \
      --with-quantum-depth=16 --enable-hdri --with-png --with-zlib --with-magick-plus-plus \
      --without-jpeg --without-bzlib --without-lzma --without-zstd --without-xml --without-tiff --without-webp --without-heic \
      --without-raw --without-openjp2 --without-lcms --without-pango --without-fontconfig --without-freetype \
      --without-djvu --without-jbig --without-openexr --without-fftw --without-gslib --without-gvc --without-lqr \
      --without-raqm --without-rsvg --without-wmf --without-jxl --without-zip > "$root/logs/imagemagick-configure.log" 2>&1
    ;;
  *) echo "unknown dependency stage: $stage" >&2; exit 2;;
esac
