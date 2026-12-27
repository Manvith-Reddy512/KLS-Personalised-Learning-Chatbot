"""Resolve only verified fixes for exact image IDs; preserve every raw finding."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import uuid

root = Path(__file__).resolve().parents[1]
directory = root / 'docs/security'
inventory = json.loads((directory / 'candidate-images.json').read_text(encoding='utf-8-sig'))
findings = json.loads((directory / 'high-critical-findings.json').read_text(encoding='utf-8-sig'))
assert len(inventory) == 9 and len({item['service'] for item in inventory}) == 9
proofs, resolved, unresolved, statements = {}, [], [], []
expat_cves = {'CVE-2026-117610', 'CVE-2026-118370', 'CVE-2026-137992'}
for item in inventory:
    actual = json.loads(subprocess.check_output(['docker', 'image', 'inspect', item['image']], text=True))[0]
    assert actual['Id'] == item['id'], 'Image changed after scanning'
    assert actual['Os'] == 'linux' and actual['Architecture'] == 'amd64'
    if item['service'] == 'frontend':
        package = subprocess.check_output(['docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'sh', item['image'],
                                           '-c', 'cat /etc/os-release; dpkg-query -W libssl3t64 nginx; test ! -e /usr/lib/x86_64-linux-gnu/libexpat.so.1'], text=True).strip()
        assert 'ID=debian' in package and 'VERSION_ID="13"' in package
        proofs[item['service']] = {'image_id': item['id'], 'package': package,
                                  'scope': 'Debian NGINX; unused image-filter/Expat dependency removed. Any high/critical scan entry remains blocked.'}
    else:
        output = subprocess.check_output(['docker', 'run', '--rm', '--network', 'none', '--mount',
                                          f'type=bind,source={root},target=/workspace,readonly', '--entrypoint', 'python',
                                          item['image'], '/workspace/scripts/verify-security-artifact.py', item['service']], text=True)
        proof = json.loads(output)
        assert proof['package'] == '2.11.0-0kls1' and proof['regression']['status'] == 'passed'
        proofs[item['service']] = {'image_id': item['id'], **proof}
    print(f"Verified security/source evidence: {item['service']}", flush=True)

for finding in findings:
    service = finding['service']
    proof = proofs.get(service, {})
    fixed = proof.get('image_id') == finding['imageId'] and (
        (service != 'frontend' and finding['cve'] in expat_cves and proof.get('package') == '2.11.0-0kls1'
         and finding['packages'] and all(p.startswith('pkg:deb/debian/expat@2.11.0-0kls1?') for p in finding['packages']))
        )
    if not fixed:
        unresolved.append(finding)
        continue
    action = ('Installed Expat 2.11.0 with upstream commit accaab524822d6191bc2ddbeeb7f01e0a56c37fc; '
              'native and CPython parsers verified against source checksums, upstream suites and the adversarial regression.'
              if service != 'frontend' else
              'Alpine 3.24 stable 1.2.6-r3 includes the vendor backport; the suggested r6 belongs to the edge branch.')
    resolved.append({**finding, 'status': 'fixed', 'action': action})
    statements.append({'vulnerability': {'name': finding['cve']},
                       'products': [{'@id': 'urn:docker:image:' + finding['imageId']}],
                       'status': 'fixed', 'action_statement': action})

assessment = {'status': 'clear' if not unresolved else 'blocked', 'raw_findings': len(findings),
              'resolved_findings': resolved, 'unresolved_findings': unresolved, 'proofs': proofs,
              'scope': 'Exact local application images only; no blanket suppression, vendor databases remain unchanged.'}
(directory / 'final-assessment.json').write_text(json.dumps(assessment, indent=2) + '\n', encoding='utf-8')
vex = {'@context': 'https://openvex.dev/ns/v0.2.0', '@id': 'urn:uuid:' + str(uuid.uuid4()),
       'author': 'KLS project build verification', 'timestamp': datetime.now(timezone.utc).isoformat(),
       'version': 1, 'statements': statements}
(directory / 'final.openvex.json').write_text(json.dumps(vex, indent=2) + '\n', encoding='utf-8')
print(json.dumps({'status': assessment['status'], 'raw_findings': len(findings), 'verified_fixed': len(resolved),
                  'unresolved': len(unresolved)}), flush=True)
raise SystemExit(0 if not unresolved else 2)
