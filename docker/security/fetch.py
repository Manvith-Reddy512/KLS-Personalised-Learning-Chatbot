"""Fetch only checksum-pinned public build inputs."""
import hashlib
from pathlib import Path
import sys
import urllib.request

url, expected, destination = sys.argv[1:]
with urllib.request.urlopen(url, timeout=180) as response:
    data = response.read()
actual = hashlib.sha256(data).hexdigest()
if actual != expected:
    raise SystemExit(f'Source checksum mismatch: {url}: {actual}')
Path(destination).write_bytes(data)
print(f'Verified {Path(destination).name}: {actual}', flush=True)
