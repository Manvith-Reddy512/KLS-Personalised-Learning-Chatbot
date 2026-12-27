#!/bin/sh
set -eu
export DEBIAN_FRONTEND=noninteractive
# APT verifies source indices against the existing Debian archive keyring.
sed 's/^Types: deb$/Types: deb-src/' /etc/apt/sources.list.d/debian.sources > /etc/apt/sources.list.d/ocr-source.sources
apt-get update
apt-get install -y --no-install-recommends build-essential cmake pkg-config dpkg-dev libjpeg62-turbo-dev libpng-dev zlib1g-dev tesseract-ocr-eng
mkdir -p /tmp/ocr-source /opt/ocr/share/kls-security
cd /tmp/ocr-source
apt-get source leptonlib tesseract
sha256sum ./*.dsc ./*.tar.* > /opt/ocr/share/kls-security/ocr-source-sha256.txt
lept_source=$(find . -maxdepth 1 -type d -name 'leptonlib-*' | head -n 1)
tess_source=$(find . -maxdepth 1 -type d -name 'tesseract-*' | head -n 1)
test -n "$lept_source" && test -n "$tess_source"
cp "$lept_source/debian/copyright" /opt/ocr/share/kls-security/leptonica-copyright
cp "$tess_source/debian/copyright" /opt/ocr/share/kls-security/tesseract-copyright
cmake -S "$lept_source" -B /tmp/lept-build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/ocr -DCMAKE_INSTALL_LIBDIR=lib -DBUILD_SHARED_LIBS=ON -DBUILD_PROG=OFF -DSW_BUILD=OFF -DENABLE_GIF=OFF -DENABLE_TIFF=OFF -DENABLE_WEBP=OFF -DENABLE_OPENJPEG=OFF -DENABLE_JPEG=ON -DENABLE_PNG=ON -DENABLE_ZLIB=ON
cmake --build /tmp/lept-build --parallel 4
cmake --install /tmp/lept-build --strip
export PKG_CONFIG_PATH=/opt/ocr/lib/pkgconfig
export LD_LIBRARY_PATH=/opt/ocr/lib
cmake -S "$tess_source" -B /tmp/tess-build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/ocr -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_PREFIX_PATH=/opt/ocr -DBUILD_SHARED_LIBS=ON -DBUILD_TRAINING_TOOLS=OFF -DBUILD_TESTS=OFF -DOPENMP_BUILD=OFF -DGRAPHICS_DISABLED=ON -DDISABLE_ARCHIVE=ON -DDISABLE_CURL=ON -DDISABLE_TIFF=ON
cmake --build /tmp/tess-build --parallel 4
cmake --install /tmp/tess-build --strip
mkdir -p /opt/ocr/share/tessdata
cp /usr/share/tesseract-ocr/5/tessdata/eng.traineddata /opt/ocr/share/tessdata/
cp /tmp/lept-build/CMakeCache.txt /opt/ocr/share/kls-security/leptonica-build-options.txt
cp /tmp/tess-build/CMakeCache.txt /opt/ocr/share/kls-security/tesseract-build-options.txt
TESSDATA_PREFIX=/opt/ocr/share/tessdata /opt/ocr/bin/tesseract --list-langs
ldd /opt/ocr/bin/tesseract
