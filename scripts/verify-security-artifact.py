"""Inspect an exact backend artifact; emit evidence without accepting vulnerabilities."""
import contextlib
import ctypes
import hashlib
import io
import json
from pathlib import Path
import pyexpat
import runpy
import subprocess
import sys

source_output = io.StringIO()
with contextlib.redirect_stdout(source_output):
    runpy.run_path('/workspace/scripts/verify-image-source.py', run_name='__main__')
directory = Path('/usr/local/share/kls-security')
patch_hash = hashlib.sha256((directory / 'CVE-2026-137992.patch').read_bytes()).hexdigest()
assert patch_hash == '55350bc82eeb09b0626bda68f590ebdeafc271b064b947e7cbd40e4924df2351'
native = ctypes.CDLL('libexpat.so.1')
native.XML_ExpatVersion.restype = ctypes.c_char_p
assert native.XML_ExpatVersion().decode() == pyexpat.EXPAT_VERSION == 'expat_2.11.0'
assert 'libexpat.so.1' in subprocess.check_output(['ldd', pyexpat.__file__], text=True)
assert '100% tests passed' in (directory / 'expat-tests.log').read_text()
assert 'Ran 70 tests' in (directory / 'python-expat-tests.log').read_text()
assert 'OK' in (directory / 'python-expat-tests.log').read_text()
regression = subprocess.check_output([sys.executable, '/workspace/scripts/probe-expat-regression.py', '--expect-fixed'], text=True)
ocr = {}
if sys.argv[1] == 'ingestion-service':
    binary = Path('/usr/local/bin/tesseract')
    assert binary.is_file(), 'Minimal OCR runtime is required after ECR findings'
    linkage = subprocess.check_output(['ldd', str(binary)], text=True)
    for name in ('libxml2', 'libtiff', 'libsasl2', 'libarchive', 'libcurl'):
        assert name not in linkage, f'Unnecessary vulnerable OCR dependency: {name}'
        for library_directory in (Path('/usr/lib/x86_64-linux-gnu'), Path('/usr/local/lib')):
            assert not list(library_directory.glob(name + '.so*')), f'Unexpected installed component: {name}'
    versions = subprocess.check_output([str(binary), '--version'], text=True, stderr=subprocess.STDOUT)
    assert 'libpng' in versions and 'libjpeg' in versions and 'libtiff' not in versions
    ocr = {'versions': versions, 'linkage': linkage,
           'source_sha256': (directory / 'ocr-source-sha256.txt').read_text(),
           'tesseract_binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
           'eng_model_sha256': hashlib.sha256(Path('/usr/local/share/tessdata/eng.traineddata').read_bytes()).hexdigest(),
           'removed_components': ['libxml2', 'libtiff', 'libsasl2', 'libarchive', 'libcurl']}
print(json.dumps({'source': source_output.getvalue().strip(), 'python_expat': pyexpat.EXPAT_VERSION,
                  'package': subprocess.check_output(['dpkg-query', '-W', '-f=${Version}', 'libexpat1'], text=True),
                  'patch_sha256': patch_hash,
                  'native_binary_sha256': hashlib.sha256(Path('/usr/lib/x86_64-linux-gnu/libexpat.so.1').read_bytes()).hexdigest(),
                  'python_extension_sha256': hashlib.sha256(Path(pyexpat.__file__).read_bytes()).hexdigest(),
                  'regression': json.loads(regression), 'ocr': ocr}), flush=True)
