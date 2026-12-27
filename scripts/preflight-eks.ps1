[CmdletBinding()]
param([string]$ConfigMapPath = 'k8s/eks/configmap.yaml', [string]$KustomizationPath = 'k8s/eks/kustomization.yaml', [string]$ServiceAccountsPath = 'k8s/eks/service-accounts.yaml')
$ErrorActionPreference = 'Stop'
foreach ($path in @($ConfigMapPath, $KustomizationPath, $ServiceAccountsPath)) {
  if (-not (Test-Path $path)) { throw "Required EKS manifest missing: $path" }
}
$config = Get-Content $ConfigMapPath -Raw
foreach ($required in @('ENVIRONMENT: "production"','DB_BACKEND: "dynamodb"','STORAGE_BACKEND: "s3"','AUTH_PROVIDER: "cognito"','DYNAMODB_REGION: "ap-south-2"','S3_REGION: "ap-south-2"')) {
  if (-not $config.Contains($required)) { throw "EKS production configuration missing/incorrect: $required" }
}
if ($config -match 'REPLACE_|CHANGE_ME|localhost|mongodb|mongo|dynamodb-local|minio|AUTH_PROVIDER:\s*"local"') { throw 'EKS ConfigMap contains a placeholder or local-only backend setting.' }
foreach ($path in @($KustomizationPath, $ServiceAccountsPath)) {
  $content = Get-Content $path -Raw
  if ($content -match 'REPLACE_ACCOUNT_ID|123456789012|replace-[a-z-]+-repository') { throw "$path still contains AWS account, role, or ECR image placeholders." }
}
if ((Get-Content $KustomizationPath -Raw) -match '(?m)^\s*newTag:\s*IMAGE_TAG\s*$') { throw "$KustomizationPath still has 'newTag: IMAGE_TAG'. Replace it with the immutable tag pushed by scripts/build-and-push-ecr.ps1." }
$rendered = kubectl kustomize k8s/eks --load-restrictor LoadRestrictionsNone
if ($LASTEXITCODE -ne 0) { throw 'EKS manifest rendering failed.' }
$text = $rendered -join "`n"
if ($text -match 'REPLACE_|IMAGE_TAG|kls3/[^\s]+:dev|dynamodb-local|minio:9000|host.minikube.internal') { throw 'Rendered manifest contains unresolved or local-only configuration.' }
if ($text -match 'kls.example.com') { throw 'Configure the ingress hostname before enabling ingress.' }
Write-Host 'EKS configuration preflight passed. This checks manifests only; it does not contact AWS or validate live IAM policies.' -ForegroundColor Green
