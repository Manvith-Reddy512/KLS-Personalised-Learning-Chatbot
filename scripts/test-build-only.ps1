$ErrorActionPreference = 'Stop'
$global:klsBuildOnlyCalls = [System.Collections.Generic.List[object]]::new()
function global:docker {
    $global:klsBuildOnlyCalls.Add(@($args))
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'image') { 'linux/amd64' }
}
function global:kubectl { throw 'BuildOnly must never invoke kubectl' }
function global:minikube { throw 'BuildOnly must never invoke minikube' }
$before = $env:DOCKER_BUILDKIT
try {
    & (Join-Path $PSScriptRoot 'deploy-local.ps1') -BuildOnly -SkipBuild -Tag regression-only
    if ($global:klsBuildOnlyCalls.Count -ne 9) { throw 'Expected nine image inspections' }
    if ($env:DOCKER_BUILDKIT -ne $before) { throw 'BuildKit environment was not restored' }
    $global:klsBuildOnlyCalls.Clear()
    & (Join-Path $PSScriptRoot 'deploy-local.ps1') -BuildOnly -NoCache -Tag regression-only
    if ($global:klsBuildOnlyCalls.Count -ne 11) { throw 'Expected two secure bases and nine application builds' }
    foreach ($call in $global:klsBuildOnlyCalls) {
        if ($call[0] -ne 'build' -or $call -notcontains '--no-cache') { throw 'Expected uncached build arguments' }
    }
    if ($env:DOCKER_BUILDKIT -ne $before) { throw 'BuildKit environment was not restored' }
    Write-Host 'BuildOnly regression passed: nine inspections, two secure bases plus nine uncached builds, no Kubernetes/Minikube calls, environment restored.'
} finally {
    Remove-Item Function:\docker,Function:\kubectl,Function:\minikube
    Remove-Variable klsBuildOnlyCalls -Scope Global
}
