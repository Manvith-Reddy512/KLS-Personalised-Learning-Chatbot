[CmdletBinding()]
param([string]$Tag = 'cloud-v3-20261201-final', [switch]$Resume, [ValidateSet('ingestion-service')][string]$Service)
$ErrorActionPreference = 'Stop'
$previousConfig = $env:DOCKER_CONFIG
$previousHost = $env:DOCKER_HOST
$temporary = Join-Path (Join-Path $PSScriptRoot '../artifacts') ('.ecr-auth-' + [Guid]::NewGuid().ToString('N'))
try {
    $assessment = Get-Content (Join-Path $PSScriptRoot '../docs/security/final-assessment.json') -Raw | ConvertFrom-Json
    if ($assessment.status -ne 'clear') { throw 'Final application security gate is not clear.' }
    $planRaw = aws freetier get-account-plan-state --region us-east-1 --output json
    if ($LASTEXITCODE -ne 0) { throw 'Cannot verify account plan.' }
    $plan = $planRaw | ConvertFrom-Json
    if ($plan.accountPlanType -ne 'FREE' -or $plan.accountPlanStatus -ne 'ACTIVE') { throw 'An active Free account plan is required.' }
    $endpoint = docker context inspect --format '{{.Endpoints.docker.Host}}'
    if ($LASTEXITCODE -ne 0 -or -not $endpoint) { throw 'Cannot identify Docker engine.' }
    $token = aws ecr get-authorization-token --region ap-south-2 --query 'authorizationData[0].authorizationToken' --output text
    if ($LASTEXITCODE -ne 0 -or -not $token) { throw 'ECR authentication failed.' }
    New-Item -ItemType Directory -Path $temporary | Out-Null
    $configuration = @{auths=@{'463556655498.dkr.ecr.ap-south-2.amazonaws.com'=@{auth=$token}}}
    $configuration | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $temporary 'config.json') -Encoding ASCII
    Remove-Variable token,configuration
    $env:DOCKER_HOST = $endpoint
    $env:DOCKER_CONFIG = $temporary
    if ($Service) {
        if ($Tag -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$') { throw 'Invalid immutable tag.' }
        $account = aws sts get-caller-identity --query Account --output text
        if ($LASTEXITCODE -ne 0 -or $account -ne '463556655498') { throw 'Wrong AWS account.' }
        $inventory = Get-Content (Join-Path $PSScriptRoot '../docs/security/cloud-images.json') -Raw | ConvertFrom-Json
        $item = @($inventory | Where-Object { $_.service -eq $Service })
        $reference = "kls/${Service}:$Tag"
        $actual = docker image inspect $reference --format '{{.Id}}'
        if ($LASTEXITCODE -ne 0 -or $item.Count -ne 1 -or $item[0].id -ne $actual -or $item[0].image -ne $reference) { throw 'Single-image fix does not match the prepared release inventory.' }
        $remote = "463556655498.dkr.ecr.ap-south-2.amazonaws.com/$reference"
        docker tag $actual $remote
        if ($LASTEXITCODE -ne 0) { throw 'Fix tagging failed.' }
        docker push $remote
        if ($LASTEXITCODE -ne 0) { throw 'Fix publication failed; existing immutable tags are preserved.' }
    } else {
        & (Join-Path $PSScriptRoot 'publish-cloud-release.ps1') -Tag $Tag -Push -SkipBuild -Preauthenticated -AllowRoot -Resume:$Resume
    }
} finally {
    $env:DOCKER_CONFIG = $previousConfig
    $env:DOCKER_HOST = $previousHost
    $configurationPath = Join-Path $temporary 'config.json'
    if (Test-Path -LiteralPath $configurationPath) { Remove-Item -LiteralPath $configurationPath -Force }
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
}

