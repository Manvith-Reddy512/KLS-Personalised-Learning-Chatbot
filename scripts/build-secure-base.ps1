[CmdletBinding()]
param([switch]$NoCache)
$ErrorActionPreference = 'Stop'
$previous = $env:DOCKER_BUILDKIT
Push-Location (Join-Path $PSScriptRoot '..')
try {
    $env:DOCKER_BUILDKIT = '0'
    $arguments = @('build','--pull','-f','docker/security/Dockerfile','-t','kls3/python-secure:3.12.16-expat2.11.0-kls1')
    if ($NoCache) { $arguments += '--no-cache' }
    & docker @arguments .
    if ($LASTEXITCODE -ne 0) { throw 'Verified Expat base build failed' }
    $ocrArguments = @('build','-f','docker/security/ocr/Dockerfile','-t','kls3/ocr-secure:20261201-png-jpeg')
    if ($NoCache) { $ocrArguments += '--no-cache' }
    & docker @ocrArguments docker/security/ocr
    if ($LASTEXITCODE -ne 0) { throw 'Minimal OCR base build failed' }
} finally { $env:DOCKER_BUILDKIT = $previous; Pop-Location }
