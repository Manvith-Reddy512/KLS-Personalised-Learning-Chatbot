"""Private browser access relay using the already verified frontend image.

kubectl port-forward cannot target an AWS ALB directly. A tiny NGINX relay lets
the existing localhost Cognito callback remain unchanged while traffic traverses
the ALB. No new image, server, public endpoint or AWS permissions are needed.
"""
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def configure():
    report = json.loads((ROOT / 'docs/validation/private-load-balancer.json').read_text())
    host = report['outputs']['DnsName']
    assert host.startswith('internal-') and host.endswith('.elb.amazonaws.com')
    release = json.loads((ROOT / 'docs/security/ecr-release.json').read_text())
    frontend = next(item for item in release['images'] if item['service'] == 'frontend')
    image = '463556655498.dkr.ecr.ap-south-2.amazonaws.com/kls/frontend@' + frontend['digest']
    config = '''server {
  listen 8080;
  client_max_body_size 26m;
  resolver kube-dns.kube-system.svc.cluster.local valid=30s ipv6=off;
  location = /relay-health { return 200 'ok'; }
  location / {
    set $alb "http://ALB_HOST";
    proxy_pass $alb;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header Connection "";
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 900s;
    proxy_send_timeout 900s;
    proxy_buffering off;
    proxy_request_buffering off;
    add_header X-KLS-Access-Path private-alb always;
  }
}
'''.replace('ALB_HOST', host)
    objects = [
        {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'private-alb-access', 'namespace': 'kls3'},
         'data': {'default.conf': config}},
        {'apiVersion': 'apps/v1', 'kind': 'Deployment',
         'metadata': {'name': 'private-alb-access', 'namespace': 'kls3'},
         'spec': {'replicas': 1, 'selector': {'matchLabels': {'app': 'private-alb-access'}},
                  'template': {'metadata': {'labels': {'app': 'private-alb-access'}},
                               'spec': {'automountServiceAccountToken': False,
                                        'nodeSelector': {'kls-workload': 'app'},
                                        'containers': [{'name': 'relay', 'image': image,
                                            'ports': [{'containerPort': 8080}],
                                            'resources': {'requests': {'cpu': '10m', 'memory': '16Mi'},
                                                          'limits': {'cpu': '100m', 'memory': '64Mi'}},
                                            'readinessProbe': {'httpGet': {'path': '/relay-health', 'port': 8080}},
                                            'livenessProbe': {'httpGet': {'path': '/relay-health', 'port': 8080}},
                                            'volumeMounts': [{'name': 'config', 'mountPath': '/etc/nginx/conf.d', 'readOnly': True}]}],
                                        'volumes': [{'name': 'config', 'configMap': {'name': 'private-alb-access'}}]}}}},
        {'apiVersion': 'v1', 'kind': 'Service', 'metadata': {'name': 'private-alb-access', 'namespace': 'kls3'},
         'spec': {'type': 'ClusterIP', 'selector': {'app': 'private-alb-access'},
                  'ports': [{'port': 80, 'targetPort': 8080}]}}
    ]
    path = ROOT / 'k8s/eks/private-alb-access.json'
    path.write_text(json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': objects}, indent=2) + '\n')
    k = ['kubectl', '--kubeconfig', str(ROOT / 'artifacts/kubeconfig-demo.yaml'), '-n', 'kls3']
    subprocess.run(k + ['apply', '--dry-run=server', '-f', str(path)], check=True)
    subprocess.run(k + ['apply', '-f', str(path)], check=True)
    subprocess.run(k + ['rollout', 'status', 'deployment/private-alb-access', '--timeout=180s'], check=True)
    print('Private access relay Ready: localhost -> relay -> internal ALB -> frontend replicas.', flush=True)


if __name__ == '__main__':
    configure()
