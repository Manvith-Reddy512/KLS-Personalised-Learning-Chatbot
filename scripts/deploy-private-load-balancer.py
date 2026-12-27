"""One private ALB on existing EKS application workers. No account upgrade.

CloudFormation owns the ALB, listener, target group and its security rules.
The existing application ASG attachment is additive and handled explicitly.
Rerun after replacing the managed application node group. No controller needed.
"""
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
REGION = 'ap-south-2'
STACK = 'kls-private-frontend-alb'
K = ['kubectl', '--kubeconfig', str(ROOT / 'artifacts/kubeconfig-demo.yaml'), '-n', 'kls3']


def run(args, body=None):
    result = subprocess.run(args, input=body, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return result.stdout


def aws(service, operation, *args, region=REGION):
    value = run(['aws', service, operation, '--region', region, *args, '--output', 'json'])
    return json.loads(value) if value.strip() else {}


plan = aws('freetier', 'get-account-plan-state', region='us-east-1')
assert plan['accountPlanType'] == 'FREE' and plan['accountPlanStatus'] == 'ACTIVE'
assert aws('sts', 'get-caller-identity')['Account'] == '463556655498'
cluster = aws('eks', 'describe-cluster', '--name', 'kls-cloud-v3-demo')['cluster']
network = cluster['resourcesVpcConfig']
vpc = network['vpcId']
cidr = aws('ec2', 'describe-vpcs', '--vpc-ids', vpc)['Vpcs'][0]['CidrBlock']
node_group = aws('eks', 'describe-nodegroup', '--cluster-name', cluster['name'],
                 '--nodegroup-name', 'kls-app')['nodegroup']
groups = [x['name'] for x in node_group['resources']['autoScalingGroups']]
assert len(groups) == 1
sg = network['clusterSecurityGroupId']
ref = lambda name: {'Ref': name}
get = lambda name, attr: {'Fn::GetAtt': [name, attr]}
template = {
    'AWSTemplateFormatVersion': '2010-09-09',
    'Description': 'Private KLS frontend ALB on existing application workers. No public endpoint.',
    'Resources': {
        'AlbSecurityGroup': {'Type': 'AWS::EC2::SecurityGroup', 'Properties': {
            'GroupDescription': 'KLS private ALB HTTP from project VPC only', 'VpcId': vpc,
            'SecurityGroupIngress': [{'IpProtocol': 'tcp', 'FromPort': 80, 'ToPort': 80, 'CidrIp': cidr}],
            'SecurityGroupEgress': [{'IpProtocol': 'tcp', 'FromPort': 30083, 'ToPort': 30083,
                                     'DestinationSecurityGroupId': sg}]}},
        'NodeIngress': {'Type': 'AWS::EC2::SecurityGroupIngress', 'Properties': {
            'GroupId': sg, 'IpProtocol': 'tcp', 'FromPort': 30083, 'ToPort': 30083,
            'SourceSecurityGroupId': ref('AlbSecurityGroup'), 'Description': 'Private KLS ALB to frontend NodePort'}},
        'LoadBalancer': {'Type': 'AWS::ElasticLoadBalancingV2::LoadBalancer', 'Properties': {
            'Name': 'kls-private-frontend', 'Scheme': 'internal', 'Type': 'application',
            'IpAddressType': 'ipv4', 'Subnets': network['subnetIds'],
            'SecurityGroups': [ref('AlbSecurityGroup')],
            'LoadBalancerAttributes': [{'Key': 'idle_timeout.timeout_seconds', 'Value': '900'}],
            'Tags': [{'Key': 'Project', 'Value': 'KLS-CLOUD-V3'}]}},
        'TargetGroup': {'Type': 'AWS::ElasticLoadBalancingV2::TargetGroup', 'Properties': {
            'Name': 'kls-private-frontend', 'VpcId': vpc, 'TargetType': 'instance',
            'Port': 30083, 'Protocol': 'HTTP', 'HealthCheckPath': '/',
            'HealthCheckIntervalSeconds': 15, 'HealthyThresholdCount': 2,
            'Matcher': {'HttpCode': '200'},
            'TargetGroupAttributes': [{'Key': 'deregistration_delay.timeout_seconds', 'Value': '30'}]}},
        'HttpListener': {'Type': 'AWS::ElasticLoadBalancingV2::Listener', 'Properties': {
            'LoadBalancerArn': ref('LoadBalancer'), 'Port': 80, 'Protocol': 'HTTP',
            'DefaultActions': [{'Type': 'forward', 'TargetGroupArn': ref('TargetGroup')}]}}
    },
    'Outputs': {'DnsName': {'Value': get('LoadBalancer', 'DNSName')},
                'LoadBalancerArn': {'Value': ref('LoadBalancer')},
                'TargetGroupArn': {'Value': ref('TargetGroup')}}
}
path = ROOT / 'aws/cloudformation/private-frontend-alb.json'
path.write_text(json.dumps(template, indent=2) + '\n')
print('Validated FREE/ACTIVE plan; preparing private ALB stack.', flush=True)
aws('cloudformation', 'validate-template', '--template-body', 'file://' + str(path))
run(K + ['apply', '-f', str(ROOT / 'k8s/eks/frontend-load-balancer.yaml')])
patch = {'spec': {'replicas': 2, 'template': {'spec': {'affinity': {'podAntiAffinity': {
    'preferredDuringSchedulingIgnoredDuringExecution': [{'weight': 100, 'podAffinityTerm': {
        'topologyKey': 'kubernetes.io/hostname', 'labelSelector': {'matchLabels': {'app': 'frontend'}}}}]}}}}}}
run(K + ['patch', 'deployment', 'frontend', '--type=merge', '-p', json.dumps(patch)])
print(run(K + ['rollout', 'status', 'deployment/frontend', '--timeout=300s']), flush=True)
print(run(['aws', 'cloudformation', 'deploy', '--stack-name', STACK, '--region', REGION,
           '--template-file', str(path), '--no-fail-on-empty-changeset',
           '--tags', 'Project=KLS-CLOUD-V3']), flush=True)
outputs = {x['OutputKey']: x['OutputValue'] for x in aws('cloudformation', 'describe-stacks',
            '--stack-name', STACK)['Stacks'][0]['Outputs']}
for group in groups:
    aws('autoscaling', 'attach-load-balancer-target-groups', '--auto-scaling-group-name', group,
        '--target-group-arns', outputs['TargetGroupArn'])
print('Attached existing application Auto Scaling group; waiting for healthy targets.', flush=True)
run(['aws', 'elbv2', 'wait', 'target-in-service', '--region', REGION,
     '--target-group-arn', outputs['TargetGroupArn']])
health = aws('elbv2', 'describe-target-health', '--target-group-arn', outputs['TargetGroupArn'])
assert len(health['TargetHealthDescriptions']) == 2
assert all(x['TargetHealth']['State'] == 'healthy' for x in health['TargetHealthDescriptions'])
plan = aws('freetier', 'get-account-plan-state', region='us-east-1')
assert plan['accountPlanType'] == 'FREE' and plan['accountPlanStatus'] == 'ACTIVE'
report = {'stack': STACK, 'scheme': 'internal', 'url': 'http://' + outputs['DnsName'],
          'outputs': outputs, 'application_auto_scaling_groups': groups,
          'target_health': health, 'account_plan': plan['accountPlanType'],
          'account_status': plan['accountPlanStatus']}
(ROOT / 'docs/validation/private-load-balancer.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps({'private_url': report['url'], 'healthy_node_targets': 2, 'frontend_replicas': 2,
                  'plan': 'FREE/ACTIVE'}), flush=True)
from importlib.util import spec_from_file_location, module_from_spec
spec = spec_from_file_location('private_access', ROOT / 'scripts/configure-private-alb-access.py')
access = module_from_spec(spec)
spec.loader.exec_module(access)
access.configure()
