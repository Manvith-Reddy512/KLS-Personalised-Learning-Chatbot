"""Generate the small EKS demo stack using existing networking and base roles."""
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]
ref = lambda name: {'Ref': name}
attr = lambda name, field: {'Fn::GetAtt': [name, field]}
sub = lambda text: {'Fn::Sub': text}
resources = {}
resources['Cluster'] = {'Type': 'AWS::EKS::Cluster', 'Properties': {
    'Name': ref('ClusterName'), 'Version': '1.37',
    'RoleArn': 'arn:aws:iam::463556655498:role/kls-eks-cluster-role',
    'AccessConfig': {'AuthenticationMode': 'API', 'BootstrapClusterCreatorAdminPermissions': True},
    'ResourcesVpcConfig': {'SubnetIds': ['subnet-0c3615322de029132', 'subnet-05fb52451a78f167d'],
                          'EndpointPrivateAccess': True, 'EndpointPublicAccess': True},
    'Tags': [{'Key': 'Project', 'Value': 'KLS-cloud-demo'}],
}}
resources['Oidc'] = {'Type': 'AWS::IAM::OIDCProvider', 'Properties': {
    'Url': attr('Cluster', 'OpenIdConnectIssuerUrl'), 'ClientIdList': ['sts.amazonaws.com'],
}}
issuer = {'Fn::Select': [1, {'Fn::Split': ['https://', attr('Cluster', 'OpenIdConnectIssuerUrl')]}]}


def workload_role(logical, role_name, namespace, account, policies=None, managed=None):
    trust = {'Version': '2012-10-17', 'Statement': [{
        'Effect': 'Allow', 'Principal': {'Federated': '${Provider}'},
        'Action': 'sts:AssumeRoleWithWebIdentity',
        'Condition': {'StringEquals': {'${Issuer}:aud': 'sts.amazonaws.com',
                                      '${Issuer}:sub': f'system:serviceaccount:{namespace}:{account}'}},
    }]}
    props = {'RoleName': role_name, 'AssumeRolePolicyDocument': {'Fn::Sub': [json.dumps(trust), {
        'Provider': ref('Oidc'), 'Issuer': issuer,
    }]}}
    if policies:
        props['Policies'] = policies
    if managed:
        props['ManagedPolicyArns'] = managed
    resources[logical] = {'Type': 'AWS::IAM::Role', 'Properties': props}


for service in ['user-service', 'document-service', 'ingestion-service', 'chat-orchestrator-service']:
    logical = ''.join(part.title() for part in service.split('-')) + 'Role'
    workload_role(logical, 'kls-' + service, 'kls3', service, policies=[{
        'PolicyName': 'KlsServiceAccess',
        'PolicyDocument': json.loads((root / 'aws' / 'iam' / f'{service}-policy.json').read_text()),
    }])
workload_role('EbsRole', 'kls-ebs-csi-role', 'kube-system', 'ebs-csi-controller-sa',
              managed=['arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy'])
for name, count in [('app', 2), ('ollama', 1)]:
    props = {'ClusterName': ref('Cluster'), 'NodegroupName': 'kls-' + name,
             'NodeRole': 'arn:aws:iam::463556655498:role/kls-eks-node-role',
             'Subnets': ['subnet-0c3615322de029132', 'subnet-05fb52451a78f167d'],
             'InstanceTypes': ['m7i-flex.large'], 'AmiType': 'AL2023_x86_64_STANDARD',
             'CapacityType': 'ON_DEMAND', 'DiskSize': 20,
             'ScalingConfig': {'MinSize': {'Fn::If': ['WorkersEnabled', count, 0]},
                               'MaxSize': count, 'DesiredSize': {'Fn::If': ['WorkersEnabled', count, 0]}},
             'Labels': {'kls-workload': name}, 'Tags': {'Project': 'KLS-cloud-demo'}}
    if name == 'ollama':
        props['Taints'] = [{'Key': 'kls-workload', 'Value': 'ollama', 'Effect': 'NO_SCHEDULE'}]
    resources[name.title() + 'Nodes'] = {'Type': 'AWS::EKS::Nodegroup', 'Properties': props}
resources['EbsAddon'] = {'Type': 'AWS::EKS::Addon', 'DependsOn': ['AppNodes', 'OllamaNodes'], 'Properties': {
    'ClusterName': ref('Cluster'), 'AddonName': 'aws-ebs-csi-driver',
    'AddonVersion': 'v1.68.1-eksbuild.1', 'ServiceAccountRoleArn': attr('EbsRole', 'Arn'),
    'ResolveConflicts': 'OVERWRITE',
}}
# Optional access role for a future authorized IAM identity. AWS root cannot
# AssumeRole; the root cluster creator was verified to access this cluster directly.
resources['DemoAdminRole'] = {'Type': 'AWS::IAM::Role', 'Properties': {
    'RoleName': 'kls-eks-demo-admin',
    'AssumeRolePolicyDocument': {'Version': '2012-10-17', 'Statement': [{
        'Effect': 'Allow', 'Principal': {'AWS': 'arn:aws:iam::463556655498:root'},
        'Action': 'sts:AssumeRole',
    }]},
    'Policies': [{'PolicyName': 'DescribeDemoCluster', 'PolicyDocument': {
        'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow', 'Action': 'eks:DescribeCluster',
                                            'Resource': attr('Cluster', 'Arn')}]}}],
}}
resources['DemoAdminAccess'] = {'Type': 'AWS::EKS::AccessEntry', 'Properties': {
    'ClusterName': ref('Cluster'), 'PrincipalArn': attr('DemoAdminRole', 'Arn'), 'Type': 'STANDARD',
    'AccessPolicies': [{'PolicyArn': 'arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy',
                       'AccessScope': {'Type': 'cluster'}}],
}}
template = {'AWSTemplateFormatVersion': '2010-09-09',
            'Description': 'KLS university demo: EKS, three bounded nodes, IRSA and EBS CSI. Reuses VPC, tables, bucket and Cognito.',
            'Parameters': {'ClusterName': {'Type': 'String', 'Default': 'kls-cloud-v3-demo'},
                           'WorkersEnabled': {'Type': 'String', 'AllowedValues': ['true', 'false'], 'Default': 'true',
                                              'Description': 'Use true for initial creation so the CSI add-on can become ready. Update to false to pause workers; true restores two app nodes and one Ollama node.'}},
            'Conditions': {'WorkersEnabled': {'Fn::Equals': [ref('WorkersEnabled'), 'true']}},
            'Resources': resources,
            'Outputs': {'ClusterArn': {'Value': attr('Cluster', 'Arn')},
                        'KubectlRoleArn': {'Value': attr('DemoAdminRole', 'Arn')}}}
destination = root / 'aws' / 'cloudformation' / 'eks-demo.json'
destination.write_text(json.dumps(template, indent=2) + '\n', encoding='utf-8')
print(destination)
