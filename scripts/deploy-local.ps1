[CmdletBinding()]
param(
    [string]$Profile = 'kls-cloud-v3-test',
    [int]$Memory = 6144,
    [int]$Cpus = 4,
    [string]$OllamaUrl = 'http://host.minikube.internal:11434',
    [string]$Tag = '',
    [switch]$SkipBuild,
    [switch]$UseExistingCluster,
    [switch]$NoCache,
    [switch]$BuildOnly
)
$ErrorActionPreference = 'Stop'
$previousBuildKit = $env:DOCKER_BUILDKIT
$env:DOCKER_BUILDKIT = '0'
function Run([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed (exit $LASTEXITCODE)" }
}
function New-Key {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ([BitConverter]::ToString($bytes)).Replace('-', '').ToLowerInvariant()
}
if ($Profile -in @('minikube','kls-test') -and -not $UseExistingCluster -and -not $BuildOnly) { throw 'Use a dedicated new profile, or explicitly select -UseExistingCluster after inspecting its workloads.' }
Push-Location (Join-Path $PSScriptRoot '..')
try {
    if (-not $BuildOnly) {
    if ($UseExistingCluster) {
    Run minikube @('status','-p',$Profile)
    } else {
    Run minikube @('start','-p',$Profile,'--driver=docker','--container-runtime=containerd',"--memory=$Memory","--cpus=$Cpus")
    }
    }
    $k = @('--context',$Profile,'-n','kls3')
    if (-not $Tag) {
    if ($SkipBuild) {
        throw '-SkipBuild requires an existing -Tag'
    }

    $Tag = 'local-' +
        [DateTime]::UtcNow.ToString('yyyyMMddHHmmss') +
        '-' +
        [Guid]::NewGuid().ToString('N').Substring(0,6)
}

Write-Host "Deployment image tag: $Tag" -ForegroundColor Cyan
    $services = @('user-service','document-service','ingestion-service','embedding-service','retrieval-service','context-builder-service','llm-service','chat-orchestrator-service','frontend')
    if (-not $SkipBuild) { & (Join-Path $PSScriptRoot 'build-secure-base.ps1') -NoCache:$NoCache }
    $buildOptions = @('build')
    if ($NoCache) { $buildOptions += '--no-cache' }
    if (-not $BuildOnly) {
    # Verify host Ollama from a pod before expensive builds.
    Run kubectl ($k + @('apply','-f','k8s/eks/namespace.yaml'))
    $probe = 'ollama-check-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
    # Check model inventory through the same endpoint the application pods will use.
    # curl output goes to a file so kubectl's pod lifecycle messages cannot corrupt JSON.
    $probeCommand = 'set -eu; curl -fsS --max-time 15 "$1/api/tags" > /tmp/tags.json; cat /tmp/tags.json'
    # Read logs after completion: attaching to a fast curl process can lose JSON bytes.
    try {
        Run kubectl ($k + @('run',$probe,'--restart=Never','--image=curlimages/curl:8.12.1','--quiet','--command','--','sh','-c',$probeCommand,'sh',$OllamaUrl.TrimEnd('/')))
        Run kubectl ($k + @('wait','--for=jsonpath={.status.phase}=Succeeded',"pod/$probe",'--timeout=120s'))
        $probeOutput = & kubectl @k logs $probe
        if ($LASTEXITCODE -ne 0) { throw 'Pod-reachable Ollama inventory logs failed' }
    } finally {
        & kubectl @k delete pod $probe --ignore-not-found --wait=false | Out-Null
    }
    $models = ($probeOutput -join "`n") | ConvertFrom-Json
    foreach ($model in @('qwen3:1.7b','nomic-embed-text:latest')) {
        if ($models.models.name -notcontains $model) { throw "Missing host Ollama model: $model" }
    }
    $existing = & kubectl @k get secret kls3-secrets --ignore-not-found -o name
    if ($LASTEXITCODE -ne 0) { throw 'Secret lookup failed' }
    if (-not $existing) {
        Run kubectl ($k + @('create','secret','generic','kls3-secrets',"--from-literal=INTERNAL_API_KEY=$(New-Key)","--from-literal=JWT_SECRET=$(New-Key)","--from-literal=S3_ACCESS_KEY=$(New-Key)","--from-literal=S3_SECRET_KEY=$(New-Key)"))
    }
    }
    foreach ($service in $services) {

    $image = "kls3/${service}:$Tag"

    Write-Host "`n===== $service =====" -ForegroundColor Cyan

    if (-not $SkipBuild) {

        if ($service -eq 'frontend') {
            Run docker ($buildOptions + @('--pull') + @(
                '--build-arg',
                'VITE_AUTH_PROVIDER=local',
                '-t', $image,
                'frontend'
            ))
        }
        else {
            Run docker ($buildOptions + @(
                '-f', "services/$service/Dockerfile",
                '-t', $image,
                '.'
            ))
        }

    }
    else {
        $platform = & docker image inspect $image --format '{{.Os}}/{{.Architecture}}'
        if ($LASTEXITCODE -ne 0 -or $platform -ne 'linux/amd64') { throw "Missing or incompatible image: $image ($platform)" }
        Write-Host "Verified $image ($platform)"
    }

    if (-not $BuildOnly) {
    Write-Host "Loading $image into Minikube"

    Run minikube @(
        '-p', $Profile,
        'image', 'load', $image
    )

    }
    Write-Host "COMPLETED: $service" -ForegroundColor Green
}

if ($BuildOnly) {
    Write-Host "All images built or inspected; no Kubernetes changes." -ForegroundColor Green
    Write-Host "Image tag: $Tag"
    return
}
    # Render locally; never apply the EKS overlay. Replace tags before first pod creation.
    $rendered = & kubectl kustomize k8s/local --load-restrictor LoadRestrictionsNone
    if ($LASTEXITCODE -ne 0) { throw 'Local manifest render failed' }
    $manifest = ($rendered -join "`n").Replace(':dev',":$tag").Replace('http://host.minikube.internal:11434',$OllamaUrl)
    # The bucket job is idempotent but completed jobs do not rerun; remove only this job.
    Run kubectl ($k + @('delete','job','silo-bucket-init','--ignore-not-found'))
    Run kubectl ($k + @('apply','-f','k8s/storage.yaml','-f','k8s/infrastructure.yaml'))
    foreach ($infra in @('dynamodb-local','redis','qdrant','silo')) { Run kubectl ($k + @('rollout','status',"statefulset/$infra",'--timeout=300s')) }
    Run kubectl ($k + @('apply','-f','k8s/silo-bucket-job.yaml'))
    Run kubectl ($k + @('wait','--for=condition=complete','job/silo-bucket-init','--timeout=300s'))
    $manifest | & kubectl @k apply -f -
    if ($LASTEXITCODE -ne 0) { throw 'Manifest apply failed' }
    foreach ($service in $services) { Run kubectl ($k + @('rollout','status',"deployment/$service",'--timeout=300s')) }
    Run kubectl ($k + @('get','pods','-o','wide'))
    Write-Host "Ready for functional testing: kubectl --context $Profile -n kls3 port-forward svc/frontend 3000:80"
} finally { $env:DOCKER_BUILDKIT = $previousBuildKit; Pop-Location }
