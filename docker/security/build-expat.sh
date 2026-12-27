#!/bin/sh
set -eu
mkdir -p /build /out/security
cd /build
python /security/fetch.py https://github.com/libexpat/libexpat/releases/download/R_2_11_0/expat-2.11.0.tar.xz 61e7614b602201c28a189dafee78f5bceaee192bbde46a930752ff09cf5542fa expat.tar.xz
python /security/fetch.py https://www.python.org/ftp/python/3.12.16/Python-3.12.16.tar.xz b5796915dc45ff745cfb4e990a7e7c93d6f546328a102ce31448d69ebc37575c python.tar.xz
echo '55350bc82eeb09b0626bda68f590ebdeafc271b064b947e7cbd40e4924df2351  /security/expat/CVE-2026-137992.patch' | sha256sum -c -
tar -xf expat.tar.xz
patch --fuzz=0 -d expat-2.11.0 -p2 -i /security/expat/CVE-2026-137992.patch
cmake -S expat-2.11.0 -B expat-build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr -DCMAKE_INSTALL_LIBDIR=lib/x86_64-linux-gnu -DEXPAT_BUILD_TESTS=ON -DEXPAT_BUILD_TOOLS=OFF -DEXPAT_BUILD_EXAMPLES=OFF -DEXPAT_BUILD_DOCS=OFF -DEXPAT_SHARED_LIBS=ON
cmake --build expat-build --parallel 2
if ! ctest --test-dir expat-build --output-on-failure > /out/security/expat-tests.log 2>&1; then cat /out/security/expat-tests.log; exit 1; fi
cat /out/security/expat-tests.log
DESTDIR=/build/package cmake --install expat-build
mkdir -p package/DEBIAN package/usr/share/doc/libexpat1
cp expat-2.11.0/COPYING package/usr/share/doc/libexpat1/copyright
cat > package/DEBIAN/control <<'EOF'
Package: libexpat1
Source: expat
Version: 2.11.0-0kls1
Architecture: amd64
Maintainer: KLS build <build@localhost>
Depends: libc6 (>= 2.38)
Section: libs
Priority: optional
Description: Expat 2.11.0 with the merged upstream CVE-2026-137992 fix
 Upstream commit accaab524822d6191bc2ddbeeb7f01e0a56c37fc.
 The package version explicitly identifies the project backport.
EOF
dpkg-deb --root-owner-group --build package /out/libexpat1.deb
dpkg -i /out/libexpat1.deb
ldconfig
# Official Python embeds Expat statically. Rebuild its matching extension against
# the patched shared library as well, so ElementTree uses the fix, not old 2.9.0.
tar -xf python.tar.xz
cd Python-3.12.16
./configure --with-system-expat --without-ensurepip --disable-test-modules > /out/security/python-configure.log
suffix=$(python3-config --extension-suffix)
make -j2 "Modules/pyexpat$suffix"
cp "Modules/pyexpat$suffix" /out/
cp "Modules/pyexpat$suffix" /usr/local/lib/python3.12/lib-dynload/
if ! PYTHONPATH=/build/Python-3.12.16/Lib python -m unittest test.test_pyexpat > /out/security/python-expat-tests.log 2>&1; then cat /out/security/python-expat-tests.log; exit 1; fi
cat /out/security/python-expat-tests.log
cp /security/expat/CVE-2026-137992.patch /out/security/
cp /security/verify-expat.py /out/security/
python /security/verify-expat.py
