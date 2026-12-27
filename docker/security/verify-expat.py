"""Verify patched native/Python parsers and the duplicate-DTD regression."""
import ctypes
import json
import pyexpat
import subprocess
import sys
import time

library = ctypes.CDLL('libexpat.so.1')
library.XML_ExpatVersion.restype = ctypes.c_char_p
native = library.XML_ExpatVersion().decode()
if native != 'expat_2.11.0' or pyexpat.EXPAT_VERSION != native:
    raise SystemExit(f'Wrong Expat linkage: native={native}, Python={pyexpat.EXPAT_VERSION}')
code = "import pyexpat; p=pyexpat.ParserCreate(); p.Parse('<!DOCTYPE r [' + '<!ATTLIST r a CDATA #IMPLIED>' * 100000 + ']><r a=\"x\"/>', True)"
started = time.monotonic()
subprocess.run([sys.executable, '-c', code], check=True, timeout=10)
print(json.dumps({'native': native, 'python': pyexpat.EXPAT_VERSION,
                  'upstream_patch': 'accaab524822d6191bc2ddbeeb7f01e0a56c37fc',
                  'duplicate_declarations': 100000, 'seconds': round(time.monotonic() - started, 3)}), flush=True)
