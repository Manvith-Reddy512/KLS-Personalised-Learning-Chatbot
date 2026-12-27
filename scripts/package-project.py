"""Create a source handoff archive without credentials, dependencies or runtime data."""
import hashlib
import json
from pathlib import Path
import zipfile

root = Path(__file__).resolve().parents[1]
destination = root / 'artifacts'
destination.mkdir(exist_ok=True)
archive = destination / 'KLS-CLOUD-V3-DEMO-20261201.zip'
allowed = {'aws', 'docker', 'docs', 'frontend', 'k8s', 'monitoring', 'scripts', 'services', 'shared'}
excluded = {'node_modules', 'dist', '.git', '.venv', 'venv', '__pycache__', '.pytest_cache', '.mypy_cache', '.aws', '.codex', '.agents'}
files = []
for path in root.rglob('*'):
    if not path.is_file():
        continue
    relative = path.relative_to(root)
    if len(relative.parts) > 1 and relative.parts[0] not in allowed:
        continue
    if any(part in excluded for part in relative.parts):
        continue
    if path.name.startswith('.env') and path.name != '.env.example':
        continue
    if path.suffix in {'.pyc', '.zip', '.log', '.pem', '.key', '.pfx'} or path.name.endswith('backup'):
        continue
    files.append(path)
manifest = []
with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as output:
    for path in sorted(files):
        relative = path.relative_to(root).as_posix()
        data = path.read_bytes()
        output.writestr('KLS-CLOUD-V3-DEMO/' + relative, data)
        manifest.append({'path': relative, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
with zipfile.ZipFile(archive) as check:
    if check.testzip() is not None or len(check.infolist()) != len(files):
        raise RuntimeError('Archive verification failed')
(destination / 'project-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
digest = hashlib.sha256(archive.read_bytes()).hexdigest()
(destination / (archive.name + '.sha256')).write_text(digest + '  ' + archive.name + '\n', encoding='utf-8')
print(f'{archive}: {len(files)} files, {archive.stat().st_size} bytes, SHA256 {digest}')
