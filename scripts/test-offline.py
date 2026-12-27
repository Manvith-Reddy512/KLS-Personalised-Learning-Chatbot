"""Run installed backend tests with isolated service import paths (Python 3.12).

Requires test and service requirements plus Tesseract. No live integration
environment variables are set here; configured integration suites opt in themselves.
"""
import os
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
services = ['user-service', 'document-service', 'ingestion-service', 'embedding-service',
            'retrieval-service', 'context-builder-service', 'llm-service', 'chat-orchestrator-service']
groups = [(name, [str(root / 'services' / name)]) for name in services]
groups += [('', ['shared/common/tests/test_dynamo.py', 'shared/common/tests/test_storage_backends.py']),
           ('llm-service', ['shared/common/tests/test_bedrock_provider.py']),
           ('embedding-service', ['shared/common/tests/test_qdrant_dimensions.py'])]
failed = False
for service, paths in groups:
    env = os.environ.copy()
    # Keep explicitly installed test tooling paths, but put this service before /app.
    env['PYTHONPATH'] = os.pathsep.join([str(root / 'services' / service), str(root), env.get('PYTHONPATH', '')])
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    print(f'Testing {service or "shared"}: {", ".join(paths)}', flush=True)
    result = subprocess.run([sys.executable, '-m', 'pytest', '-p', 'no:cacheprovider',
                             '-q', '--tb=short', *paths], env=env, cwd=root)
    failed |= result.returncode != 0
raise SystemExit(1 if failed else 0)
