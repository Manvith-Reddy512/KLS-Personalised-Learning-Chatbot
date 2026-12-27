[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Context, [string]$Namespace = 'kls3', [string]$SecretName = 'kls3-secrets')
$ErrorActionPreference = 'Stop'
if ($Context -notmatch '^arn:aws:eks:ap-south-2:463556655498:cluster/.+$') { throw 'Use the full EKS cluster ARN context, not a local context or alias.' }
if ($Namespace -ne 'kls3') { throw 'Namespace must match the IRSA trust policies.' }
if (-not $env:INTERNAL_API_KEY -or $env:INTERNAL_API_KEY.Length -lt 32) { throw 'Set INTERNAL_API_KEY to a random value of at least 32 characters.' }
$identity = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -ne 0 -or $identity -ne '463556655498') { throw 'Wrong AWS account or AWS authentication failed.' }
$clusterName = ($Context -split '/')[-1]
$endpoint = aws eks describe-cluster --region ap-south-2 --name $clusterName --query cluster.endpoint --output text
if ($LASTEXITCODE -ne 0 -or -not $endpoint) { throw 'Cannot verify EKS endpoint.' }
$server = kubectl --context $Context config view --minify -o jsonpath='{.clusters[0].cluster.server}'
if ($LASTEXITCODE -ne 0 -or $server -ne $endpoint) { throw 'Kubeconfig endpoint does not match AWS EKS.' }
$actual = kubectl --context $Context config view --minify -o jsonpath='{.clusters[0].name}'
if ($LASTEXITCODE -ne 0 -or $actual -ne $Context) { throw 'EKS context verification failed.' }
$existing = kubectl --context $Context -n $Namespace get secret $SecretName --ignore-not-found -o name
if ($LASTEXITCODE -ne 0) { throw 'Secret lookup failed.' }
if ($existing) { Write-Host 'Existing secret preserved. Rotation must be coordinated separately.'; return }
$manifest = kubectl --context $Context -n $Namespace create secret generic $SecretName --from-literal=INTERNAL_API_KEY=$env:INTERNAL_API_KEY --dry-run=client -o yaml
if ($LASTEXITCODE -ne 0) { throw 'Secret rendering failed.' }
$manifest | kubectl --context $Context -n $Namespace create -f -
if ($LASTEXITCODE -ne 0) { throw 'Secret creation failed.' }
Write-Host 'EKS application secret created.'
