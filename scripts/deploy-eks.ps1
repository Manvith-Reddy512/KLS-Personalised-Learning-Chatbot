[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Context,[switch]$Apply)
$ErrorActionPreference = 'Stop'
if ($Context -notmatch '^arn:aws:eks:ap-south-2:463556655498:cluster/.+$') { throw 'Use the full EKS cluster ARN context.' }
Push-Location (Join-Path $PSScriptRoot '..')
try {
  $assessment = Get-Content docs/security/final-assessment.json -Raw | ConvertFrom-Json
  $release = Get-Content docs/security/ecr-release.json -Raw | ConvertFrom-Json
  if ($assessment.status -ne 'clear' -or $release.status -ne 'clear' -or @($release.images).Count -ne 9) { throw 'Application image and ECR security gates must both be clear.' }
  $identity = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -ne 0 -or $identity -ne '463556655498') { throw 'Wrong AWS account or AWS authentication failed.' }
$clusterName = ($Context -split '/')[-1]
$endpoint = aws eks describe-cluster --region ap-south-2 --name $clusterName --query cluster.endpoint --output text
if ($LASTEXITCODE -ne 0 -or -not $endpoint) { throw 'Cannot verify EKS endpoint.' }
$server = kubectl --context $Context config view --minify -o jsonpath='{.clusters[0].cluster.server}'
if ($LASTEXITCODE -ne 0 -or $server -ne $endpoint) { throw 'Kubeconfig endpoint does not match AWS EKS.' }
$actual = kubectl --context $Context config view --minify -o jsonpath='{.clusters[0].name}'
  if ($LASTEXITCODE -ne 0 -or $actual -ne $Context) { throw 'EKS context verification failed.' }
  & "$PSScriptRoot/preflight-eks.ps1"
  & "$PSScriptRoot/check-eks-nodes.ps1" -Context $Context
  $manifest = kubectl kustomize k8s/eks --load-restrictor LoadRestrictionsNone
  if ($LASTEXITCODE -ne 0) { throw 'Render failed.' }
  $renderedText = $manifest -join "`n"
  foreach ($image in $release.images) {
    $repository = "463556655498.dkr.ecr.ap-south-2.amazonaws.com/kls/$($image.service)"
    if (-not $renderedText.Contains("${repository}:$($image.tag)@$($image.digest)") -and -not $renderedText.Contains("${repository}@$($image.digest)")) { throw "Rendered image is not the verified immutable release: $($image.service)" }
  }
  kubectl --context $Context get namespace kls3
  if ($LASTEXITCODE -ne 0) { throw 'Create the namespace explicitly first.' }
  kubectl --context $Context -n kls3 get secret kls3-secrets -o name
  if ($LASTEXITCODE -ne 0) { throw 'Create the application secret first.' }
  kubectl --context $Context get csidriver ebs.csi.aws.com
  if ($LASTEXITCODE -ne 0) { throw 'Install EBS CSI first.' }
  $manifest | kubectl --context $Context apply --dry-run=server -f -
  if ($LASTEXITCODE -ne 0) { throw 'Server validation failed.' }
  if ($Apply) {
    $manifest | kubectl --context $Context apply -f -
    if ($LASTEXITCODE -ne 0) { throw 'Apply failed.' }
    & "$PSScriptRoot/check-eks-ready.ps1" -Context $Context
  } else { Write-Host 'Dry run passed; no resources applied. Use -Apply only after approval.' }
} finally { Pop-Location }
