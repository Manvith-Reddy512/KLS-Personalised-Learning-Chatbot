"""Read ECR Basic scan evidence, bind exact image IDs and pin a cleared release."""
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess

root = Path(__file__).resolve().parents[1]
directory = root / 'docs/security'
images = json.loads((directory / 'cloud-images.json').read_text(encoding='utf-8-sig'))
assessment = json.loads((directory / 'final-assessment.json').read_text())
assert assessment['status'] == 'clear'
report_directory = directory / 'ecr'
report_directory.mkdir(exist_ok=True)
known_fixed = {'CVE-2026-117610', 'CVE-2026-118370', 'CVE-2026-137992'}


def aws(operation, arguments):
    result = subprocess.run(['aws', 'ecr', operation, '--region', 'ap-south-2',
                             *arguments, '--output', 'json'], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f'{operation}: {result.stderr.strip()}')
    return json.loads(result.stdout)


def verify(image):
    service = image['service']
    assert assessment['proofs'][service]['image_id'] == image['id'], f'Unassessed release artifact: {service}'
    tag = image['image'].rsplit(':', 1)[1]
    arguments = ['--repository-name', 'kls/' + service, '--image-ids', 'imageTag=' + tag]
    fetched = aws('batch-get-image', arguments)
    assert len(fetched['images']) == 1 and not fetched.get('failures'), service
    remote = fetched['images'][0]
    manifest = json.loads(remote['imageManifest'])
    # Containerd image stores identify a single-platform image by its manifest;
    # classic Docker stores identify it by its config. Verify the exact SHA in
    # the matching representation rather than confusing these two digests.
    digest = remote['imageId']['imageDigest']
    config_digest = manifest['config']['digest']
    assert image['id'] in (digest, config_digest), f'Remote image differs: {service}'
    scan = aws('describe-image-scan-findings', ['--repository-name', 'kls/' + service,
                                               '--image-id', 'imageTag=' + tag])
    (report_directory / (service + '.json')).write_text(json.dumps(scan, indent=2) + '\n')
    status = scan['imageScanStatus']['status']
    if status != 'COMPLETE':
        return {'service': service, 'status': 'pending', 'scan_status': status}
    resolved, unresolved = [], []
    for finding in scan.get('imageScanFindings', {}).get('findings', []):
        if finding.get('severity') not in ('HIGH', 'CRITICAL'):
            continue
        attributes = {value['key']: value['value'] for value in finding.get('attributes', [])}
        fixed = (service != 'frontend' and finding['name'] in known_fixed
                 and attributes.get('package_name') in ('expat', 'libexpat1')
                 and attributes.get('package_version') == '2.11.0-0kls1'
                 and assessment['proofs'][service]['image_id'] == image['id'])
        (resolved if fixed else unresolved).append(finding)
    return {'service': service, 'status': 'clear' if not unresolved else 'blocked',
            'image_id': image['id'], 'digest': digest, 'config_digest': config_digest,
            'identity_kind': 'manifest' if image['id'] == digest else 'config',
            'tag': tag, 'scan_status': status, 'verified_fixed': resolved,
            'unresolved_findings': unresolved}


with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
    results = list(executor.map(verify, images))
status = 'clear' if all(item['status'] == 'clear' for item in results) else 'blocked'
report = {'status': status, 'scanner': 'AWS ECR BASIC (existing scan-on-push configuration)', 'images': results}
(directory / 'ecr-release.json').write_text(json.dumps(report, indent=2) + '\n')
for item in results:
    print(f"{item['service']}: {item['status']} / {item['scan_status']}", flush=True)
if status != 'clear':
    raise SystemExit(2)
path = root / 'k8s/eks/kustomization.yaml'
text = path.read_text()
for item in results:
    pattern = r'(    newName: 463556655498\.dkr\.ecr\.ap-south-2\.amazonaws\.com/kls/' + re.escape(item['service']) + r'\n)    newTag: [^\n]+(?:\n    digest: [^\n]+)?'
    text, count = re.subn(pattern, lambda match: match[1] + '    newTag: ' + item['tag'] + '\n    digest: ' + item['digest'], text)
    assert count == 1, item['service']
text = text.replace('# Fixed release cloud-v3;', '# Verified immutable release;')
path.write_text(text)
vex = json.loads((directory / 'final.openvex.json').read_text())
for statement in vex['statements']:
    local_id = statement['products'][0]['@id'].removeprefix('urn:docker:image:')
    for item in results:
        if item['image_id'] == local_id:
            statement['products'].append({'@id': '463556655498.dkr.ecr.ap-south-2.amazonaws.com/kls/' + item['service'] + '@' + item['digest']})
(directory / 'cloud.openvex.json').write_text(json.dumps(vex, indent=2) + '\n')
print('Nine exact remote image identities verified; Basic scans cleared and EKS manifests pinned by digest.')
