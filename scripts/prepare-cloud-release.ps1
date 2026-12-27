[CmdletBinding()]
param([string]$Tag = 'cloud-v3-20261201-final')
$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot '..')
$previous = $env:DOCKER_BUILDKIT
try {
    $assessment = Get-Content docs/security/final-assessment.json -Raw | ConvertFrom-Json
    if ($assessment.status -ne 'clear' -or @($assessment.unresolved_findings).Count -gt 0) { throw 'Final security assessment is not clear' }
    $inventory = Get-Content docs/security/candidate-images.json -Raw | ConvertFrom-Json
    foreach ($item in $inventory | Where-Object { $_.service -ne 'frontend' }) {
        $actual = docker image inspect $item.image --format '{{.Id}}'
        if ($LASTEXITCODE -ne 0 -or $actual -ne $item.id) { throw "Candidate image changed: $($item.service)" }
        if ($assessment.proofs.($item.service).image_id -ne $actual) { throw 'Security evidence does not match candidate image' }
        docker tag $actual "kls/$($item.service):$Tag"
        if ($LASTEXITCODE -ne 0) { throw 'Backend release tagging failed' }
    }
    $env:DOCKER_BUILDKIT = '0'
    docker build --pull -t "kls/frontend:$Tag" --build-arg VITE_AUTH_PROVIDER=cognito --build-arg VITE_COGNITO_DOMAIN=https://ap-south-2eatr7dlho.auth.ap-south-2.amazoncognito.com --build-arg VITE_COGNITO_CLIENT_ID=706ucnhut11rrhadd9d4v3d9ma --build-arg VITE_COGNITO_REDIRECT_URI=http://localhost:3000/auth/callback --build-arg VITE_COGNITO_LOGOUT_URI=http://localhost:3000/login --build-arg 'VITE_COGNITO_SCOPES=openid email profile' frontend
    if ($LASTEXITCODE -ne 0) { throw 'Cognito frontend build failed' }
    $frontendId = docker image inspect "kls/frontend:$Tag" --format '{{.Id}}'
    if ($LASTEXITCODE -ne 0 -or $frontendId -ne $assessment.proofs.frontend.image_id) { throw 'Production frontend differs from the scanned artifact. Scan this exact Cognito image and reassess before publishing.' }
    $images = foreach ($item in $inventory) {
        $reference = "kls/$($item.service):$Tag"
        $raw = docker image inspect $reference
        if ($LASTEXITCODE -ne 0) { throw 'Release image missing' }
        $metadata = ($raw | ConvertFrom-Json)[0]
        @{service=$item.service;image=$reference;id=$metadata.Id;architecture=$metadata.Architecture;os=$metadata.Os;auth=$(if ($item.service -eq 'frontend') {'cognito'} else {'runtime-configured'})}
    }
    $images | ConvertTo-Json -Depth 5 | Set-Content -Encoding UTF8 docs/security/cloud-images.json
    Write-Host 'Nine cloud release images prepared; nothing pushed and no Kubernetes changes.'
} finally { $env:DOCKER_BUILDKIT = $previous; Pop-Location }

