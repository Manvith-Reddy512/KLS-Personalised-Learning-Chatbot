# CloudWatch dashboards for the KLS demo

Two native CloudWatch dashboards are deployed and verified in ap-south-2:

- KLS-Application-Demo shows eight backend readiness values, healthy-service total, HTTP request snapshots and HTTP 5xx snapshots.
- KLS-Infrastructure-Demo shows existing EC2, EBS, DynamoDB, EKS, Cognito and ECR metrics using the exact published dimensions.

The five-minute kls-cloudwatch-collector CronJob reuses the verified ingestion image by digest. It publishes exactly ten standard-resolution streams in KLS/Demo: eight ServiceUp streams and two aggregate HTTP counters. Probe/metrics traffic is excluded; counters include internal HTTP calls and can fall when a service restarts or is unreachable. They are not a request-rate or rolling-latency measurement.

Initial verification: eight healthy services, 60 cumulative HTTP requests, zero 5xx responses. Both dashboard bodies, all ten custom metric datapoints and real EC2 CPU data passed API verification. See docs/validation/monitoring-verified.json.

The account remains FREE/ACTIVE. At setup there were no other custom metrics and no existing dashboards in the inspected account/region. Two dashboards and ten custom streams fit the published CloudWatch free-tier allowances; infrastructure uses default AWS service metrics. No EC2 detailed monitoring, Container Insights, log ingestion, paid query APIs, alarms, extra workers, volumes, or public endpoints were enabled. Existing cluster/storage usage still consumes account credits.

Setup and verification from the project root:

    python scripts/deploy-monitoring.py
    python scripts/verify-monitoring.py

These require an authenticated AWS CLI for the project account and the project EKS kubeconfig. The preparer refuses an observed custom-metric/dashboard allowance conflict. The IRSA role kls-monitoring-collector trusts only system:serviceaccount:kls3:monitoring-collector and permits only cloudwatch:PutMetricData in KLS/Demo. No static AWS keys are stored in the CronJob.

Dashboard links:
https://ap-south-2.console.aws.amazon.com/cloudwatch/home?region=ap-south-2#dashboards/dashboard/KLS-Application-Demo
https://ap-south-2.console.aws.amazon.com/cloudwatch/home?region=ap-south-2#dashboards/dashboard/KLS-Infrastructure-Demo

A signed-in AWS console session is required. Allow five minutes for the next collector sample. Missing application data for more than two intervals calls for checking CronJob logs and worker availability. The infrastructure dashboard has discovered instance IDs; rerun setup after replacing workers. S3 daily storage metrics were not published at setup and are not shown as live data.

Application logs remain available through kubectl logs. Centralized CloudWatch logs and notification alarms are future work; they were not silently enabled. This role, CronJob and the dashboards are managed by these scripts outside the original EKS CloudFormation stack; include them in any explicitly approved later teardown.

Pricing reference: https://aws.amazon.com/cloudwatch/pricing/

