"""Compare a backend image with a read-only /workspace source mount."""
from pathlib import Path
import sys

service = sys.argv[1]
checked = 0
for source, installed in ((Path('/workspace/services') / service / 'app', Path('/app/app')),
                          (Path('/workspace/shared'), Path('/app/shared'))):
    def files(root):
        return {p.relative_to(root): p for p in root.rglob('*.py')
                if 'tests' not in p.relative_to(root).parts}
    wanted, actual = files(source), files(installed)
    if wanted.keys() != actual.keys():
        raise SystemExit(f'{service}: source file inventory differs')
    for relative, path in wanted.items():
        # Normalize line endings because host extraction can convert LF to CRLF.
        if path.read_text(encoding='utf-8-sig') != actual[relative].read_text(encoding='utf-8-sig'):
            raise SystemExit(f'{service}: source differs: {relative}')
        checked += 1
for source, installed in ((Path('/workspace/shared/requirements.txt'), Path('/tmp/shared-requirements.txt')),
                          (Path('/workspace/services') / service / 'requirements.txt', Path('/tmp/service-requirements.txt'))):
    if source.read_text() != installed.read_text():
        raise SystemExit(f'{service}: requirements differ: {source}')
print(f'{service}: {checked} runtime Python files and requirement inputs match')
