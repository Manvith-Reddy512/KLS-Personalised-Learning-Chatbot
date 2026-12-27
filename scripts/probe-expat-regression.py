"""Bounded, offline comparison for the upstream duplicate-attribute DoS regression."""
import json
import pyexpat
import subprocess
import sys
import time

code = "import pyexpat; p=pyexpat.ParserCreate(); p.Parse('<!DOCTYPE doc [' + '<!ATTLIST r a CDATA #IMPLIED>' * 100000 + ']><doc>' + '<r/>' * 100000 + '</doc>', True)"
started = time.monotonic()
try:
    result = subprocess.run([sys.executable, '-c', code], timeout=10, capture_output=True)
    status = 'passed' if result.returncode == 0 else 'parser_error'
except subprocess.TimeoutExpired:
    status = 'timeout'
print(json.dumps({'version': pyexpat.EXPAT_VERSION, 'status': status,
                  'seconds': round(time.monotonic() - started, 3), 'declarations': 100000, 'elements': 100000}), flush=True)
if '--expect-fixed' in sys.argv and (pyexpat.EXPAT_VERSION != 'expat_2.11.0' or status != 'passed'):
    raise SystemExit('Patched parser regression failed')
