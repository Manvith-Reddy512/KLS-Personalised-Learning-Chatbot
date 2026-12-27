# Deployed CloudWatch monitoring

Native application and infrastructure dashboards are deployed and verified. See monitoring/cloudwatch/README.md at the project root for metric scope, console links, free-tier boundaries, deployment and verification commands. The five-minute collector uses IRSA and the existing verified ingestion image. No Container Insights add-on, detailed EC2 monitoring or centralized log ingestion was enabled.

Evidence is in docs/validation/monitoring-deployment.json and docs/validation/monitoring-verified.json. Application logs remain available with kubectl logs. Centralized logs and alarms require separate scope/cost review.
