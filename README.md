# Host KLS on AWS

These steps target the existing KLS AWS environment in `ap-south-2`. Use an authorized AWS CLI session, Docker Desktop with Linux containers, `kubectl`, and Python. Run the commands from the project root in PowerShell.

1. Prepare the AWS resources. The [EKS CloudFormation template](aws/cloudformation/eks-demo.json) provisions the cluster, EC2 node groups, workload IAM roles and EBS CSI. It expects the project VPC subnets and cluster/node IAM roles to exist. The app also expects nine `kls/*` ECR repositories, an S3 bucket, four DynamoDB tables and a Cognito user pool with a public app client. For another AWS account, substitute its resource IDs, ARNs and registry names throughout the templates, EKS overlay and scripts. Configure Cognito with `http://localhost:3000/auth/callback` and `http://localhost:3000/login`.

2. Build and push the nine application images. Use a fresh immutable release tag.

   ```powershell
   aws login
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\publish-cloud-release.ps1 -Tag cloud-v3-my-release -Push
   ```

   Wait for ECR scans to finish and check that the images have zero HIGH or CRITICAL findings. Update each application image tag **and digest** in `k8s/eks/kustomization.yaml` to match the verified image. For the existing release, use the digests already pinned in the overlay and skip rebuilding.

3. Connect to the EKS cluster. Create the namespace and, on first setup, create `kls3-secrets` with the internal API key using `scripts/create-k8s-secret.ps1`. Keep the key outside Git. The setup command below uses a project-specific kubeconfig.

   ```powershell
   New-Item -ItemType Directory -Force artifacts | Out-Null
   aws eks update-kubeconfig --region ap-south-2 --name kls-cloud-v3-demo --kubeconfig artifacts/kubeconfig-demo.yaml
   $env:KUBECONFIG = Join-Path (Get-Location) 'artifacts/kubeconfig-demo.yaml'
   kubectl apply -f k8s/eks/namespace.yaml
   ```

   For a new namespace, set `INTERNAL_API_KEY` in the current PowerShell session to a random value of at least 32 characters, then run `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\create-k8s-secret.ps1 -Context (kubectl config current-context)`. Remove the environment variable afterward with `Remove-Item Env:INTERNAL_API_KEY`.

4. Apply the EKS manifests. For a new cluster, omit `private-alb-access.json` from the overlay until step 5 generates the relay configuration for the new load balancer.

   ```powershell
   kubectl kustomize --load-restrictor LoadRestrictionsNone k8s/eks | kubectl apply --dry-run=server -f -
   kubectl kustomize --load-restrictor LoadRestrictionsNone k8s/eks | kubectl apply -f -
   kubectl -n kls3 get deployments,statefulsets,pods,pvc
   ```

5. On initial setup, provision the internal load balancer and monitoring. These scripts are configured for the project account. Wait for the workloads and persistent storage to become ready.

   ```powershell
   python scripts/deploy-private-load-balancer.py
   python scripts/deploy-monitoring.py
   ```

6. Start the private access tunnel. Keep the terminal open, visit `http://localhost:3000` and sign in with Cognito.

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-cloud-demo.ps1
   ```
