"""Install the bounded CloudWatch collector and two dashboards without account upgrades."""
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

root = Path(__file__).resolve().parents[1]
directory = root / 'monitoring/cloudwatch'


def execute(arguments, missing_role=False):
    result = subprocess.run(arguments, capture_output=True, text=True, cwd=root)
    if result.returncode:
        if missing_role and 'NoSuchEntity' in result.stderr:
            return None
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return json.loads(result.stdout) if result.stdout.strip() else {}


def aws(service, operation, *arguments, **kwargs):
    return execute(['aws', service, operation, '--region', 'ap-south-2', *arguments, '--output', 'json'], **kwargs)


subprocess.run([sys.executable, str(root / 'scripts/prepare-monitoring.py')], check=True, cwd=root)
expected = json.loads((directory / 'trust.json').read_text())
role = aws('iam', 'get-role', '--role-name', 'kls-monitoring-collector', missing_role=True)
if role is None:
    aws('iam', 'create-role', '--role-name', 'kls-monitoring-collector',
        '--assume-role-policy-document', 'file://' + str(directory / 'trust.json'),
        '--description', 'KLS five minute monitoring collector restricted to the KLS Demo metric namespace',
        '--tags', 'Key=Project,Value=KLS-cloud-demo')
    print('Created monitoring role with one exact service-account trust.', flush=True)
else:
    assert role['Role']['AssumeRolePolicyDocument'] == expected, 'Existing role trust differs; preserved unchanged'
aws('iam', 'put-role-policy', '--role-name', 'kls-monitoring-collector',
    '--policy-name', 'KlsMonitoringMetricsOnly', '--policy-document', 'file://' + str(directory / 'policy.json'))
kube = ['kubectl', '--kubeconfig', str(root / 'artifacts/kubeconfig-demo.yaml'),
        '--context', 'arn:aws:eks:ap-south-2:463556655498:cluster/kls-cloud-v3-demo', '-n', 'kls3']
for extra in (['--dry-run=server'], []):
    subprocess.run([*kube, 'apply', *extra, '-f', str(directory / 'kubernetes.json')], check=True)
job = 'kls-monitoring-initial-' + datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')
subprocess.run([*kube, 'create', 'job', job, '--from=cronjob/kls-cloudwatch-collector'], check=True)
wait = subprocess.run([*kube, 'wait', '--for=condition=complete', 'job/' + job, '--timeout=180s'])
logs = subprocess.check_output([*kube, 'logs', 'job/' + job], text=True)
print(logs, flush=True)
if wait.returncode:
    raise RuntimeError('Collector did not complete; dashboards have not been published')
summary = json.loads(logs.strip().splitlines()[-1])
assert summary['metrics_published'] == 10 and summary['healthy_services'] == 8
for name, filename in [('KLS-Application-Demo', 'application-dashboard.json'),
                       ('KLS-Infrastructure-Demo', 'infrastructure-dashboard.json')]:
    response = aws('cloudwatch', 'put-dashboard', '--dashboard-name', name,
                   '--dashboard-body', 'file://' + str(directory / filename))
    assert not response.get('DashboardValidationMessages'), response
    print('Published ' + name, flush=True)
evidence = {'created_at': datetime.now(timezone.utc).isoformat(), 'initial_job': job, 'collector': summary,
            'dashboard_names': ['KLS-Application-Demo', 'KLS-Infrastructure-Demo'],
            'custom_metric_streams': 10, 'schedule_minutes': 5, 'new_workers': 0, 'new_volumes': 0,
            'account_plan_change': False, 'container_insights_enabled': False, 'detailed_monitoring_enabled': False}
(root / 'docs/validation/monitoring-deployment.json').write_text(json.dumps(evidence, indent=2) + '\n')
print('Monitoring deployed. No account-plan change, additional workers, volumes, agent fleet or public endpoints.')
