"""Save evidence of remaining resources after long-break shutdown."""
import importlib.util
import json
from pathlib import Path
from datetime import datetime, timezone

spec = importlib.util.spec_from_file_location('archive', Path(__file__).with_name('archive-cloud.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
checks = {}
checks['eks_clusters'] = m.aws('eks', 'list-clusters')['clusters']
checks['stacks'] = [{'name': s['StackName'], 'status': s['StackStatus']} for s in m.aws('cloudformation', 'describe-stacks')['Stacks']]
checks['instances'] = [{'id': i['InstanceId'], 'state': i['State']['Name']} for r in m.aws('ec2', 'describe-instances')['Reservations'] for i in r['Instances']]
checks['volumes'] = m.aws('ec2', 'describe-volumes')['Volumes']
checks['load_balancers'] = m.aws('elbv2', 'describe-load-balancers')['LoadBalancers']
disks = json.loads((m.DEST / 'snapshots.json').read_text())
checks['snapshots'] = [{'id': s['SnapshotId'], 'state': s['State']} for s in m.aws('ec2', 'describe-snapshots', '--snapshot-ids', *[d['snapshot'] for d in disks])['Snapshots']]
checks['retained_tables'] = [t for t in m.aws('dynamodb', 'list-tables')['TableNames'] if t.startswith('kls-')]
checks['retained_repositories'] = [r['repositoryName'] for r in m.aws('ecr', 'describe-repositories')['repositories']]
checks['cognito_preserved'] = m.aws('cognito-idp', 'describe-user-pool', '--user-pool-id', 'ap-south-2_EATr7dLho')['UserPool']['Id']
checks['s3_objects'] = len(m.aws('s3api', 'list-objects-v2', '--bucket', 'kls-documents-463556655498-ap-south-2').get('Contents', []))
checks['dashboards'] = [d['DashboardName'] for d in m.aws('cloudwatch', 'list-dashboards').get('DashboardEntries', [])]
checks['account_plan'] = json.loads(m.run(['aws', 'freetier', 'get-account-plan-state', '--region', 'us-east-1', '--output', 'json']))
checks['verified_at_utc'] = datetime.now(timezone.utc).isoformat()
checks['shutdown_complete'] = ('kls-cloud-v3-demo' not in checks['eks_clusters'] and not checks['load_balancers'] and not any(i['state'] not in ['terminated', 'shutting-down'] for i in checks['instances']) and not checks['volumes'] and all(s['state'] == 'completed' for s in checks['snapshots']))
m.save('shutdown-status.json', checks)
print(json.dumps({k: v for k, v in checks.items() if k not in ['volumes', 'load_balancers']}), flush=True)
assert checks['shutdown_complete'], 'Shutdown still has resources to resolve'
