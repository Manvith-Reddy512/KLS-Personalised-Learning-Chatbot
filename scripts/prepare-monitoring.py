"""Prepare bounded native CloudWatch dashboards and an IRSA-backed collector."""
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'monitoring/cloudwatch'
ACCOUNT, REGION, CLUSTER = '463556655498', 'ap-south-2', 'kls-cloud-v3-demo'


def aws(service, operation, *args):
    region = 'us-east-1' if service == 'freetier' else REGION
    return json.loads(subprocess.check_output(['aws', service, operation, '--region', region, *args, '--output', 'json'], text=True))


def kube(resource):
    return json.loads(subprocess.check_output(['kubectl', '--kubeconfig', str(ROOT / 'artifacts/kubeconfig-demo.yaml'),
                                             'get', resource, '-o', 'json'], text=True))


assert aws('sts', 'get-caller-identity')['Account'] == ACCOUNT
plan = aws('freetier', 'get-account-plan-state')
assert plan['accountPlanType'] == 'FREE' and plan['accountPlanStatus'] == 'ACTIVE'
catalog = aws('cloudwatch', 'list-metrics')['Metrics']
other_custom = [item for item in catalog if not item['Namespace'].startswith('AWS/') and item['Namespace'] != 'KLS/Demo']
assert not other_custom, 'Other custom metric streams require a free-tier allowance review before deployment'
names = {'KLS-Application-Demo', 'KLS-Infrastructure-Demo'}
existing = {item['DashboardName'] for item in aws('cloudwatch', 'list-dashboards').get('DashboardEntries', [])}
assert len(existing | names) <= 3, 'Dashboard allowance would be exceeded'
cluster = aws('eks', 'describe-cluster', '--name', CLUSTER)['cluster']
issuer = cluster['identity']['oidc']['issuer'].removeprefix('https://')
trust = {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow',
         'Principal': {'Federated': f'arn:aws:iam::{ACCOUNT}:oidc-provider/{issuer}'},
         'Action': 'sts:AssumeRoleWithWebIdentity', 'Condition': {'StringEquals': {
             issuer + ':aud': 'sts.amazonaws.com', issuer + ':sub': 'system:serviceaccount:kls3:monitoring-collector'}}}]}
policy = {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow', 'Action': 'cloudwatch:PutMetricData',
          'Resource': '*', 'Condition': {'StringEquals': {'cloudwatch:namespace': 'KLS/Demo'}}}]}
release = json.loads((ROOT / 'docs/security/ecr-release.json').read_text())
assert release['status'] == 'clear'
image = next(item for item in release['images'] if item['service'] == 'ingestion-service')
reference = f'{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/kls/ingestion-service@{image["digest"]}'
resources = [
    {'apiVersion': 'v1', 'kind': 'ServiceAccount', 'metadata': {'name': 'monitoring-collector', 'namespace': 'kls3',
      'annotations': {'eks.amazonaws.com/role-arn': f'arn:aws:iam::{ACCOUNT}:role/kls-monitoring-collector'}}},
    {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'kls-cloudwatch-collector', 'namespace': 'kls3'},
     'data': {'collector.py': (OUT / 'collector.py').read_text()}},
    {'apiVersion': 'batch/v1', 'kind': 'CronJob', 'metadata': {'name': 'kls-cloudwatch-collector', 'namespace': 'kls3'},
     'spec': {'schedule': '*/5 * * * *', 'concurrencyPolicy': 'Forbid', 'startingDeadlineSeconds': 120,
              'successfulJobsHistoryLimit': 2, 'failedJobsHistoryLimit': 1,
              'jobTemplate': {'spec': {'backoffLimit': 1, 'activeDeadlineSeconds': 90, 'template': {
                  'metadata': {'labels': {'app': 'kls-cloudwatch-collector'}}, 'spec': {
                      'serviceAccountName': 'monitoring-collector', 'restartPolicy': 'Never',
                      'nodeSelector': {'kls-workload': 'app'},
                      'securityContext': {'runAsNonRoot': True, 'runAsUser': 1000,
                                          'seccompProfile': {'type': 'RuntimeDefault'}},
                      'containers': [{'name': 'collector', 'image': reference, 'imagePullPolicy': 'IfNotPresent',
                         'command': ['python', '/collector/collector.py'],
                         'env': [{'name': 'AWS_REGION', 'value': REGION}],
                         'resources': {'requests': {'cpu': '25m', 'memory': '96Mi'},
                                       'limits': {'cpu': '250m', 'memory': '256Mi'}},
                         'securityContext': {'allowPrivilegeEscalation': False, 'readOnlyRootFilesystem': True,
                                             'capabilities': {'drop': ['ALL']}},
                         'volumeMounts': [{'name': 'collector', 'mountPath': '/collector', 'readOnly': True},
                                          {'name': 'temporary', 'mountPath': '/tmp'}]}],
                      'volumes': [{'name': 'collector', 'configMap': {'name': 'kls-cloudwatch-collector'}},
                                  {'name': 'temporary', 'emptyDir': {'sizeLimit': '16Mi'}}]}}}}}}
]


def metric(namespace, name, dimensions, label=None, **extra):
    row = [namespace, name]
    for key, value in dimensions.items():
        row += [key, value]
    options = {**({'label': label} if label else {}), **extra}
    return row + ([options] if options else [])


def widget(title, metrics, x, y, width=12, height=6, view='timeSeries', stat='Average', **extra):
    return {'type': 'metric', 'x': x, 'y': y, 'width': width, 'height': height,
            'properties': {'region': REGION, 'title': title, 'metrics': metrics, 'period': 300,
                           'stat': stat, 'view': view, **extra}}


services = ['user-service', 'document-service', 'ingestion-service', 'embedding-service',
            'retrieval-service', 'context-builder-service', 'llm-service', 'chat-orchestrator-service']
health = [metric('KLS/Demo', 'ServiceUp', {'ClusterName': CLUSTER, 'Service': service}, service) for service in services]
app = [{'type': 'text', 'x': 0, 'y': 0, 'width': 24, 'height': 3, 'properties': {'markdown':
        '# KLS application monitoring\nEight FastAPI services sampled every five minutes. 1 = ready and metrics reachable; 0 = failed. Missing data indicates collector/worker inactivity. HTTP snapshots exclude health, readiness and metrics probes; totals include internal HTTP calls and can reset after process restarts.'}}]
hidden = [row[:-1] + [{**row[-1], 'id': 's' + str(index), 'visible': False}] for index, row in enumerate(health)]
app.append(widget('Healthy services of 8', hidden + [[{'expression': 'SUM([' + ','.join('s' + str(i) for i in range(8)) + '])',
                   'id': 'healthy', 'label': 'Healthy services'}]], 0, 3, 6, 4, 'singleValue', 'Minimum'))
app.append(widget('HTTP requests cumulative snapshot', [metric('KLS/Demo', 'HttpRequestsTotal', {'ClusterName': CLUSTER})],
                  6, 3, 9, 4, 'singleValue', 'Maximum'))
app.append(widget('HTTP 5xx cumulative snapshot', [metric('KLS/Demo', 'Http5xxTotal', {'ClusterName': CLUSTER})],
                  15, 3, 9, 4, 'singleValue', 'Maximum'))
for index, row in enumerate(health):
    app.append(widget(services[index] + ' readiness', [row], (index % 4) * 6, 7 + (index // 4) * 3,
                      6, 3, 'singleValue', 'Minimum'))
app.append(widget('Service readiness over time', health, 0, 13, 24, 6, stat='Minimum', yAxis={'left': {'min': 0, 'max': 1}}))
app.append(widget('HTTP request counter snapshots', [metric('KLS/Demo', 'HttpRequestsTotal', {'ClusterName': CLUSTER})],
                  0, 19, stat='Maximum'))
app.append(widget('HTTP server error counter snapshots', [metric('KLS/Demo', 'Http5xxTotal', {'ClusterName': CLUSTER})],
                  12, 19, stat='Maximum'))

nodes = kube('nodes')['items']
assert len(nodes) == 3
instances = [(node['spec']['providerID'].split('/')[-1], node['metadata']['labels']['kls-workload']) for node in nodes]
volumes = [(pv['spec']['csi']['volumeHandle'], pv['spec']['claimRef']['name']) for pv in kube('pv')['items']
           if pv['spec'].get('claimRef', {}).get('namespace') == 'kls3' and pv['spec'].get('csi', {}).get('driver') == 'ebs.csi.aws.com']
tables = ['kls-users', 'kls-documents', 'kls-ingestion-jobs', 'kls-conversations']
latencies = []
for table in tables:
    candidates = [item for item in catalog if item['Namespace'] == 'AWS/DynamoDB' and item['MetricName'] == 'SuccessfulRequestLatency'
                  and {d['Name'] for d in item['Dimensions']} == {'TableName', 'Operation'}
                  and any(d['Name'] == 'TableName' and d['Value'] == table for d in item['Dimensions'])]
    assert candidates, 'No published DynamoDB latency dimension for ' + table
    candidates.sort(key=lambda item: next(d['Value'] for d in item['Dimensions'] if d['Name'] == 'Operation') != 'GetItem')
    selected = {d['Name']: d['Value'] for d in candidates[0]['Dimensions']}
    latencies.append(metric('AWS/DynamoDB', 'SuccessfulRequestLatency', selected, table + ' ' + selected['Operation']))
infra = [{'type': 'text', 'x': 0, 'y': 0, 'width': 24, 'height': 3, 'properties': {'markdown':
          '# KLS AWS infrastructure\nExisting AWS basic/service metrics only. No detailed EC2 monitoring or Container Insights was enabled. Instance IDs are discovered at deployment; regenerate after replacing workers. S3 daily storage metrics are not yet published in this account and are not presented as live data.'}}]
panels = [
 ('Worker CPU utilization', [metric('AWS/EC2', 'CPUUtilization', {'InstanceId': instance}, group + ' ' + instance) for instance, group in instances], 'Average'),
 ('Worker network bytes per five minutes', [metric('AWS/EC2', name, {'InstanceId': instance}, group + ' ' + name) for instance, group in instances for name in ('NetworkIn', 'NetworkOut')], 'Sum'),
 ('Worker status check failures', [metric('AWS/EC2', 'StatusCheckFailed', {'InstanceId': instance}, instance) for instance, _ in instances], 'Maximum'),
 ('Persistent volume read and write operations', [metric('AWS/EBS', name, {'VolumeId': volume}, claim + ' ' + name) for volume, claim in volumes for name in ('VolumeReadOps', 'VolumeWriteOps')], 'Sum'),
 ('Persistent volume queue length', [metric('AWS/EBS', 'VolumeQueueLength', {'VolumeId': volume}, claim) for volume, claim in volumes], 'Average'),
 ('DynamoDB consumed capacity', [metric('AWS/DynamoDB', name, {'TableName': table}, table + ' ' + name) for table in tables for name in ('ConsumedReadCapacityUnits', 'ConsumedWriteCapacityUnits')], 'Sum'),
 ('DynamoDB request latency in milliseconds', latencies, 'Average'),
 ('EKS API requests and server errors', [metric('AWS/EKS', name, {'ClusterName': CLUSTER}) for name in ('apiserver_request_total', 'apiserver_request_total_5XX')], 'Sum'),
 ('EKS scheduler pending pods', [metric('AWS/EKS', 'scheduler_pending_pods', {'ClusterName': CLUSTER})], 'Maximum'),
 ('Cognito sign ins and refreshes', [metric('AWS/Cognito', name, {'UserPool': 'ap-south-2_EATr7dLho', 'UserPoolClient': '706ucnhut11rrhadd9d4v3d9ma'}) for name in ('SignInSuccesses', 'TokenRefreshSuccesses')], 'Sum'),
 ('ECR image pulls', [metric('AWS/ECR', 'RepositoryPullCount', {'RepositoryName': 'kls/' + service}, service) for service in services + ['frontend']], 'Sum')]
assert sum(len(rows) for _, rows, _ in panels) <= 50
published = {(item['Namespace'], item['MetricName'], frozenset((d['Name'], d['Value']) for d in item['Dimensions'])) for item in catalog}
for _, rows, _ in panels:
    for row in rows:
        dimension_values = row[2:-1] if isinstance(row[-1], dict) else row[2:]
        signature = (row[0], row[1], frozenset(zip(dimension_values[::2], dimension_values[1::2])))
        assert signature in published, 'Unpublished infrastructure metric dimension: ' + str(row)
for index, (title, rows, stat) in enumerate(panels):
    infra.append(widget(title, rows, (index % 2) * 12, 3 + (index // 2) * 6, stat=stat))
for name, data in [('trust.json', trust), ('policy.json', policy), ('kubernetes.json', {'apiVersion': 'v1', 'kind': 'List', 'items': resources}),
                   ('application-dashboard.json', {'start': '-PT6H', 'periodOverride': 'inherit', 'widgets': app}),
                   ('infrastructure-dashboard.json', {'start': '-PT6H', 'periodOverride': 'inherit', 'widgets': infra})]:
    (OUT / name).write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
print(json.dumps({'prepared_dashboards': sorted(names), 'custom_metric_streams': 10,
                  'infrastructure_metric_references': sum(len(rows) for _, rows, _ in panels),
                  'collector_image': reference, 'new_workers': 0, 'new_volumes': 0}))
