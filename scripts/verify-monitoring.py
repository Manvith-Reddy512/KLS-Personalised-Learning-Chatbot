"""Verify dashboard bodies and real datapoints with free-tier GetMetricStatistics."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import time

root = Path(__file__).resolve().parents[1]
directory = root / 'monitoring/cloudwatch'


def aws(service, operation, arguments, region='ap-south-2'):
    return json.loads(subprocess.check_output(['aws', service, operation, '--region', region,
                                              *arguments, '--output', 'json'], text=True))


def statistics(specification):
    namespace, name, dimensions = specification
    now = datetime.now(timezone.utc)
    response = aws('cloudwatch', 'get-metric-statistics', ['--namespace', namespace, '--metric-name', name,
                   '--dimensions', *['Name=' + key + ',Value=' + value for key, value in dimensions.items()],
                   '--start-time', (now - timedelta(minutes=25)).isoformat(), '--end-time', (now + timedelta(minutes=1)).isoformat(),
                   '--period', '300', '--statistics', 'Minimum', 'Maximum', 'Average'])
    points = sorted(response.get('Datapoints', []), key=lambda item: item['Timestamp'])
    return {'namespace': namespace, 'metric': name, 'dimensions': dimensions, 'latest': points[-1] if points else None}


dashboards = []
for name, filename in [('KLS-Application-Demo', 'application-dashboard.json'),
                       ('KLS-Infrastructure-Demo', 'infrastructure-dashboard.json')]:
    live = aws('cloudwatch', 'get-dashboard', ['--dashboard-name', name])
    assert json.loads(live['DashboardBody']) == json.loads((directory / filename).read_text())
    dashboards.append({'name': name, 'arn': live['DashboardArn'],
                       'url': 'https://ap-south-2.console.aws.amazon.com/cloudwatch/home?region=ap-south-2#dashboards/dashboard/' + name})
services = ['user-service', 'document-service', 'ingestion-service', 'embedding-service',
            'retrieval-service', 'context-builder-service', 'llm-service', 'chat-orchestrator-service']
specifications = [('KLS/Demo', 'ServiceUp', {'ClusterName': 'kls-cloud-v3-demo', 'Service': service}) for service in services]
specifications += [('KLS/Demo', name, {'ClusterName': 'kls-cloud-v3-demo'}) for name in ('HttpRequestsTotal', 'Http5xxTotal')]
deadline = time.monotonic() + 240
while True:
    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(statistics, specifications))
    if all(item['latest'] is not None for item in results):
        break
    if time.monotonic() >= deadline:
        raise RuntimeError('Custom datapoints have not become available yet; dashboard deployment is recorded separately')
    time.sleep(15)
assert all(item['latest']['Minimum'] == 1 for item in results[:8])
assert results[8]['latest']['Maximum'] > 0
assert results[9]['latest']['Maximum'] >= 0
infrastructure = json.loads((directory / 'infrastructure-dashboard.json').read_text())
cpu = next(item for item in infrastructure['widgets'] if item.get('properties', {}).get('title') == 'Worker CPU utilization')
row = cpu['properties']['metrics'][0]
sample = statistics(('AWS/EC2', 'CPUUtilization', {'InstanceId': row[3]}))
assert sample['latest'] is not None
plan = aws('freetier', 'get-account-plan-state', [], 'us-east-1')
assert plan['accountPlanType'] == 'FREE' and plan['accountPlanStatus'] == 'ACTIVE'
report = {'verified_at': datetime.now(timezone.utc).isoformat(), 'dashboards': dashboards,
          'custom_metric_streams': 10, 'metrics': results, 'infrastructure_sample': sample,
          'account_plan': plan['accountPlanType'], 'account_status': plan['accountPlanStatus'],
          'validation_api': 'GetMetricStatistics only; no charged GetMetricData/GetMetricWidgetImage calls'}
(root / 'docs/validation/monitoring-verified.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps({'dashboards_verified': len(dashboards), 'healthy_services': 8,
                  'custom_streams_with_real_datapoints': len(results), 'http_requests_snapshot': results[8]['latest']['Maximum'],
                  'http_5xx_snapshot': results[9]['latest']['Maximum'], 'ec2_cpu_data': True,
                  'plan': plan['accountPlanType'], 'status': plan['accountPlanStatus']}))
