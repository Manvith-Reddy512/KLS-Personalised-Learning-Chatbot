"""Alias verified ECR manifests to one immutable release tag without reuploading layers."""
import json
from pathlib import Path
import subprocess

root = Path(__file__).resolve().parents[1]
directory = root / 'docs/security'
report = json.loads((directory / 'ecr-release.json').read_text())
assert report['status'] == 'clear' and len(report['images']) == 9
tag = 'cloud-v3-20261201-final'


def aws(operation, body):
    body = {'registryId': '463556655498', **body}
    result = subprocess.run(['aws', 'ecr', operation, '--region', 'ap-south-2',
                             '--cli-input-json', json.dumps(body), '--output', 'json'],
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f'{operation}: {result.stderr.strip()}')
    return json.loads(result.stdout)


prepared = []
for item in report['images']:
    repository = 'kls/' + item['service']
    source = aws('batch-get-image', {'repositoryName': repository,
                                    'imageIds': [{'imageDigest': item['digest']}]})
    assert len(source['images']) == 1
    existing = aws('batch-get-image', {'repositoryName': repository, 'imageIds': [{'imageTag': tag}]})
    if existing['images']:
        assert existing['images'][0]['imageId']['imageDigest'] == item['digest'], 'Immutable release tag conflict'
    prepared.append((item, source['images'][0], bool(existing['images'])))
for item, source, exists in prepared:
    if not exists:
        body = {'repositoryName': 'kls/' + item['service'], 'imageTag': tag,
                'imageManifest': source['imageManifest'], 'imageDigest': item['digest']}
        if source.get('imageManifestMediaType'):
            body['imageManifestMediaType'] = source['imageManifestMediaType']
        promoted = aws('put-image', body)
        assert promoted['image']['imageId']['imageDigest'] == item['digest']
    print(item['service'] + ': final immutable tag verified', flush=True)
images = json.loads((directory / 'cloud-images.json').read_text(encoding='utf-8-sig'))
for image in images:
    image['image'] = 'kls/' + image['service'] + ':' + tag
(directory / 'cloud-images.json').write_text(json.dumps(images, indent=2) + '\n')
print('Final release aliases created; no image layers changed or reuploaded. Re-run verify-ecr-release.py before deployment.')
