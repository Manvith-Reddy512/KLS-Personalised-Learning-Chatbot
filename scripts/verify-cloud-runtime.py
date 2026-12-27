"""Record exact release images, Ready cloud nodes, PVCs and four IRSA identities."""
import json
from pathlib import Path
import subprocess

root = Path(__file__).resolve().parents[1]
prefix = ['kubectl', '--kubeconfig', str(root / 'artifacts/kubeconfig-demo.yaml'),
          '--context', 'arn:aws:eks:ap-south-2:463556655498:cluster/kls-cloud-v3-demo']


def kubectl(*arguments):
    return subprocess.check_output([*prefix, *arguments], text=True)


release = json.loads((root / 'docs/security/ecr-release.json').read_text())
assert release['status'] == 'clear'
pods = json.loads(kubectl('-n', 'kls3', 'get', 'pods', '-o', 'json'))['items']
nodes = json.loads(kubectl('get', 'nodes', '-o', 'json'))['items']
assert len(nodes) == 3
for node in nodes:
    assert node['spec']['providerID'].startswith('aws:///')
    assert any(item['type'] == 'Ready' and item['status'] == 'True' for item in node['status']['conditions'])
result = {'cluster': prefix[-1], 'nodes': [item['metadata']['name'] for item in nodes],
          'application_images': [], 'stateful_services': [], 'irsa': {}}
for image in release['images']:
    candidates = [pod for pod in pods if pod['metadata']['labels'].get('app') == image['service']
                  and not pod['metadata'].get('deletionTimestamp')]
    deployment = json.loads(kubectl('-n', 'kls3', 'get', 'deployment', image['service'], '-o', 'json'))
    desired = deployment['spec'].get('replicas', 1)
    assert desired >= 1 and len(candidates) == desired, image['service']
    assert deployment['status'].get('availableReplicas', 0) == desired, image['service']
    for pod in candidates:
        container = pod['status']['containerStatuses'][0]
        assert container['ready'] and container['imageID'].endswith(image['digest']), image['service']
        assert container.get('lastState', {}).get('terminated', {}).get('reason') != 'OOMKilled'
        result['application_images'].append({'service': image['service'], 'pod': pod['metadata']['name'],
                                            'node': pod['spec']['nodeName'], 'image_id': container['imageID'],
                                            'restarts': container['restartCount']})
for name in ('redis', 'qdrant', 'ollama'):
    pod = next(item for item in pods if item['metadata']['name'] == name + '-0')
    assert pod['status']['containerStatuses'][0]['ready'], name
    result['stateful_services'].append({'service': name, 'pod': pod['metadata']['name'],
                                       'restarts': pod['status']['containerStatuses'][0]['restartCount']})
claims = json.loads(kubectl('-n', 'kls3', 'get', 'pvc', '-o', 'json'))['items']
assert len(claims) == 3 and all(item['status']['phase'] == 'Bound' for item in claims)
result['persistent_volumes'] = [item['metadata']['name'] for item in claims]
for service in ('user-service', 'document-service', 'ingestion-service', 'chat-orchestrator-service'):
    arn = kubectl('-n', 'kls3', 'exec', 'deployment/' + service, '--', 'python', '-c',
                  "import boto3; print(boto3.client('sts').get_caller_identity()['Arn'])").strip()
    assert arn.startswith('arn:aws:sts::463556655498:assumed-role/kls-' + service + '/'), service
    result['irsa'][service] = arn
path = root / 'docs/validation/cloud-runtime.json'
path.write_text(json.dumps(result, indent=2) + '\n')
print('Verified nine exact deployed images, three Ready AWS nodes, three persistent services/PVCs and four service-specific IRSA roles.')
