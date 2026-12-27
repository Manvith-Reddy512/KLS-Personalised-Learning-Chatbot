[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '..')
try {
    $account = aws sts get-caller-identity --query Account --output text
    if ($LASTEXITCODE -ne 0 -or $account -ne '463556655498') { throw 'Run aws login for the project account first.' }
    New-Item -ItemType Directory -Path artifacts -Force | Out-Null
    $configuration = Join-Path (Get-Location) 'artifacts/kubeconfig-demo.yaml'
    aws eks update-kubeconfig --region ap-south-2 --name kls-cloud-v3-demo --kubeconfig $configuration
    if ($LASTEXITCODE -ne 0) { throw 'Cannot configure project cluster access.' }
    $accessService = 'frontend'
    $privateRelay = kubectl --kubeconfig $configuration -n kls3 get service private-alb-access --ignore-not-found -o name
    if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect cloud access service.' }
    if ($privateRelay) { $accessService = 'private-alb-access' }
    Write-Host "Open http://localhost:3000. Keep this terminal running; AWS access service: $accessService."
    kubectl --kubeconfig $configuration -n kls3 port-forward --address 127.0.0.1 "svc/$accessService" 3000:80
    if ($LASTEXITCODE -ne 0) { throw 'Port forwarding stopped. Check AWS login and whether port 3000 is already occupied.' }
} finally { Pop-Location }
