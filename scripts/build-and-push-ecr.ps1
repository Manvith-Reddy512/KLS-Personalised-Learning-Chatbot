[CmdletBinding()]
param(
  [string]$Region = $(if ($env:AWS_REGION) { $env:AWS_REGION } else { 'ap-south-2' }),
  [string]$AccountId = $(if ($env:AWS_ACCOUNT_ID) { $env:AWS_ACCOUNT_ID } else { '463556655498' }),
  # Immutable, versioned tag required: default to a UTC build timestamp, never 'latest'.
  # Override with -Tag/$env:IMAGE_TAG using a git SHA or semver for a real release.
  [string]$Tag = $(if ($env:IMAGE_TAG) { $env:IMAGE_TAG } else { (Get-Date).ToUniversalTime().ToString('yyyyMMddHHmmss') }),
  [string]$RepositoryPrefix = $(if ($env:ECR_REPOSITORY_PREFIX) { $env:ECR_REPOSITORY_PREFIX } else { 'kls' }),
  [switch]$Push,
  [switch]$Resume,
  [switch]$Preauthenticated,
  [switch]$AllowRoot,
  [switch]$SkipBuild
)
if ($Tag -in @('latest','cloud-v2')) { throw "IMAGE_TAG/-Tag must not be 'latest'. Use an immutable, versioned tag (git SHA, build number, or semver) -- ECR repositories here use IMAGE_TAG_MUTABILITY=IMMUTABLE and will reject a push that reuses an existing tag." }
$ErrorActionPreference = 'Stop'
if (($SkipBuild -or $AllowRoot) -and -not $Push) { throw '-SkipBuild and -AllowRoot require -Push.' }
if ($Resume -and (-not $Push -or -not ($PSBoundParameters.ContainsKey('Tag') -or $env:IMAGE_TAG))) { throw '-Resume requires -Push and an explicit release tag.' }
if ($Tag -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$') { throw 'Invalid image tag.' }
$services = @('user-service','document-service','ingestion-service','embedding-service','retrieval-service','context-builder-service','llm-service','chat-orchestrator-service')
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker CLI is required. Install/start Docker Desktop and retry.' }
# Validate every input that can fail BEFORE the first build/push. All ECR repositories are
# IMMUTABLE, so a failure after some images were pushed could not be retried with the same tag.
$authProvider = if ($env:VITE_AUTH_PROVIDER) { $env:VITE_AUTH_PROVIDER } else { 'local' }
if ($Push -and $authProvider -ne 'cognito') {
  throw "Production ECR publishing requires VITE_AUTH_PROVIDER=cognito. Set Cognito build variables before -Push."
}
if ($Push) {
  foreach ($name in @('VITE_COGNITO_DOMAIN','VITE_COGNITO_CLIENT_ID','VITE_COGNITO_REDIRECT_URI','VITE_COGNITO_LOGOUT_URI')) {
    if (-not [Environment]::GetEnvironmentVariable($name)) { throw "Missing required production frontend variable: $name" }
  }
}
if ($Push) {
  if (-not $AccountId -or $AccountId -notmatch '^\d{12}$') { throw 'Set AWS_ACCOUNT_ID to the 12-digit account ID before -Push.' }
  if (-not (Get-Command aws -ErrorAction SilentlyContinue)) { throw 'AWS CLI is required for ECR publishing.' }
  $identity = aws sts get-caller-identity --query Account --output text
  if ($LASTEXITCODE -ne 0) { throw 'AWS identity check failed. Authenticate with your approved AWS SSO/profile first.' }
  if ($identity -ne $AccountId) { throw "Authenticated AWS account ($identity) does not match AWS_ACCOUNT_ID ($AccountId)." }
  $callerArn = aws sts get-caller-identity --query Arn --output text
  if ($LASTEXITCODE -ne 0 -or -not $callerArn) { throw 'Cannot verify caller ARN.' }
  if ($callerArn -match ':root$') {
    if (-not $AllowRoot) { throw 'Root publishing requires explicit -AllowRoot.' }
    Write-Warning 'Root publishing explicitly enabled; use temporary credentials only.'
  }
  foreach ($name in ($services + 'frontend')) {
    $repoOverride = [Environment]::GetEnvironmentVariable("ECR_REPO_$($name.ToUpper().Replace('-', '_'))")
    $checkRepo = if ($repoOverride) { $repoOverride } else { "$RepositoryPrefix/$name" }
    aws ecr describe-repositories --repository-names $checkRepo --region $Region *> $null
    if ($LASTEXITCODE -ne 0) { throw "ECR repository '$checkRepo' is missing. This script never creates repositories; nothing was pushed." }
  }
  $registry = "$AccountId.dkr.ecr.$Region.amazonaws.com"
  if ($Preauthenticated) {
    if (-not $env:DOCKER_CONFIG) { throw 'Preauthenticated mode requires an explicit DOCKER_CONFIG.' }
    # Immutable repositories need not contain a :latest tag. The registry validates
    # credentials on push; do not reject valid authentication for a missing image.
    $dockerConfigPath = Join-Path $env:DOCKER_CONFIG 'config.json'
    if (-not (Test-Path -LiteralPath $dockerConfigPath)) { throw 'Preauthenticated Docker config is missing.' }
    $dockerAuth = Get-Content -LiteralPath $dockerConfigPath -Raw | ConvertFrom-Json
    if (-not ($dockerAuth.auths.PSObject.Properties.Name -contains $registry) -and -not $dockerAuth.credsStore -and -not ($dockerAuth.credHelpers.PSObject.Properties.Name -contains $registry)) {
      throw 'Docker config has no credential entry/helper for the selected ECR registry.'
    }
    Remove-Variable dockerAuth
  } else {
    $password = aws ecr get-login-password --region $Region
    if ($LASTEXITCODE -ne 0) { throw 'ECR password retrieval failed.' }
    $password | docker login --username AWS --password-stdin $registry
    Remove-Variable password
    if ($LASTEXITCODE -ne 0) { throw 'ECR login failed.' }
  }
}
$localIds = @{}
function Get-LocalId([string]$name) {
  $ref = "kls/$name`:$Tag"
  $info = docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' $ref
  if ($LASTEXITCODE -ne 0 -or $info -notmatch '^(sha256:[a-f0-9]{64}) linux/amd64$') { throw "Missing or incompatible local image: $ref" }
  return ($info -split ' ')[0]
}
if ($SkipBuild) {
  foreach ($name in ($services + 'frontend')) { $localIds[$name] = Get-LocalId $name }
}
function Tag-LocalImage([string]$name,[string]$destination) {
  if ((Get-LocalId $name) -ne $localIds[$name]) { throw "Local image changed: $name" }
  docker tag $localIds[$name] $destination
  if ($LASTEXITCODE -ne 0) { throw "Docker tag failed: $name" }
  $actual = docker image inspect --format '{{.Id}}' $destination
  if ($LASTEXITCODE -ne 0 -or $actual -ne $localIds[$name]) { throw "Tagged image ID mismatch: $name" }
}
$published = @{}
$ledger = @{}
if ($Push) {
  # Fingerprint build inputs, not generated scans, ZIPs, node_modules or temporary
  # registry credentials. Otherwise a retry would fail after writing its own reports.
  $fingerprintFiles = foreach ($directory in @('services','shared','frontend','docker')) {
    Get-ChildItem -LiteralPath (Join-Path $root $directory) -Recurse -File -Force | Where-Object {
      $_.FullName -notmatch '[\\/](node_modules|dist|__pycache__|\.pytest_cache|\.venv|venv)[\\/]' -and
      $_.Extension -ne '.pyc' -and (-not $_.Name.StartsWith('.env') -or $_.Name -eq '.env.example')
    }
  }
  $fingerprintFiles += Get-Item -LiteralPath (Join-Path $root '.dockerignore'),$PSCommandPath
  $fingerprintLines = @($fingerprintFiles | Sort-Object FullName | ForEach-Object { "$($_.FullName.Substring($root.Length)):$((Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash)" })
  $fingerprintLines += @($Region,$AccountId,$RepositoryPrefix,$Tag,$authProvider,$env:VITE_COGNITO_DOMAIN,$env:VITE_COGNITO_CLIENT_ID,$env:VITE_COGNITO_REDIRECT_URI,$env:VITE_COGNITO_LOGOUT_URI,$env:VITE_COGNITO_SCOPES,$env:VITE_MAX_UPLOAD_MB,$env:VITE_MAX_IMAGE_UPLOAD_MB)
  foreach ($n in ($services + 'frontend')) { $fingerprintLines += [Environment]::GetEnvironmentVariable("ECR_REPO_$($n.ToUpper().Replace('-', '_'))") }
  $fingerprintLines += "SkipBuild=$SkipBuild"
  if ($SkipBuild) { foreach ($n in ($services + 'frontend')) { $fingerprintLines += "${n}:$($localIds[$n])" } }
  $sha = [Security.Cryptography.SHA256]::Create()
  $fingerprint = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes(($fingerprintLines -join "`n")))).Replace('-','')
  $sha.Dispose()
  $ledgerDir = Join-Path $env:LOCALAPPDATA 'KLS-release-ledgers'
  New-Item -ItemType Directory -Force -Path $ledgerDir | Out-Null
  $ledgerPath = Join-Path $ledgerDir "$AccountId-$Region-$Tag.json"
  if (Test-Path $ledgerPath) {
    if (-not $Resume) { throw 'Release ledger exists; use Resume only with unchanged inputs.' }
    $old = Get-Content $ledgerPath -Raw | ConvertFrom-Json
    if ($old.fingerprint -ne $fingerprint) { throw 'Release inputs changed; use a fresh release tag.' }
    foreach ($prop in $old.images.PSObject.Properties) { $ledger[$prop.Name] = $prop.Value }
  } elseif ($Resume) { throw 'No trusted local release ledger; cannot resume.' }
  function Save-Ledger {
    @{fingerprint=$fingerprint;images=$ledger} | ConvertTo-Json -Depth 5 | Set-Content "$ledgerPath.tmp" -Encoding UTF8
    Move-Item -Force "$ledgerPath.tmp" $ledgerPath
  }
  function Get-RemoteDigest([string]$repo) {
    $digest = aws ecr describe-images --repository-name $repo --region $Region --image-ids "imageTag=$Tag" --query 'imageDetails[0].imageDigest' --output text
    if ($LASTEXITCODE -ne 0 -or $digest -notmatch '^sha256:[a-f0-9]{64}$') { throw "Cannot verify digest for $repo" }
    return $digest
  }
  function Record-Push([string]$name,[string]$repo) { $ledger[$name] = Get-RemoteDigest $repo; Save-Ledger }
}
if ($Push) {
  foreach ($name in ($services + 'frontend')) {
    $override = [Environment]::GetEnvironmentVariable("ECR_REPO_$($name.ToUpper().Replace('-', '_'))")
    $repo = if ($override) { $override } else { "$RepositoryPrefix/$name" }
    $count = aws ecr list-images --repository-name $repo --region $Region --filter tagStatus=TAGGED --query "length(imageIds[?imageTag=='$Tag'])" --output json
    if ($LASTEXITCODE -ne 0) { throw "Cannot check release tag in $repo" }
    $published[$name] = ([int]($count | ConvertFrom-Json) -gt 0)
    if ($published[$name] -and $Resume) {
      if (-not $ledger.ContainsKey($name) -or $ledger[$name] -ne (Get-RemoteDigest $repo)) { throw "Unverified existing image in $repo; use a fresh tag." }
    }
    if (-not $published[$name] -and $ledger.ContainsKey($name)) { throw "Previously recorded image missing in $repo" }
    if ($published[$name] -and -not $Resume) { throw "Tag already exists in $repo. Use a new tag or -Resume with unchanged release inputs." }
  }
}
if ($Push) { Save-Ledger }
$previousBuildKit = $env:DOCKER_BUILDKIT
try {
$env:DOCKER_BUILDKIT = '0'
if (-not $SkipBuild) { & (Join-Path $PSScriptRoot 'build-secure-base.ps1') }
$enginePlatform = docker info --format '{{.OSType}}/{{.Architecture}}'
if ($LASTEXITCODE -ne 0 -or $enginePlatform -notmatch '^linux/(x86_64|amd64)$') { throw 'Legacy builder requires a Linux AMD64 Docker engine.' }
foreach ($service in $services) {
  $repoEnvName = "ECR_REPO_$($service.ToUpper().Replace('-', '_'))"
  $repoOverride = [Environment]::GetEnvironmentVariable($repoEnvName)
  $repo = if ($repoOverride) { $repoOverride } else { "$RepositoryPrefix/$service" }
  if ($Push) {
    aws ecr describe-repositories --repository-names $repo --region $Region *> $null
    if ($LASTEXITCODE -ne 0) { throw "ECR repository '$repo' is missing. This script never creates repositories." }
    $image = "$registry/$repo`:$Tag"
  } else { $image = "kls/$service`:$Tag" }
  if ($Push -and $published[$service]) { Write-Host "Already published: $image"; continue }
  Write-Host "Preparing $service -> $image" -ForegroundColor Cyan
  if ($SkipBuild) { Tag-LocalImage $service $image } else {
    docker build -f "services/$service/Dockerfile" -t $image .
    if ($LASTEXITCODE -ne 0) { throw "Docker build failed for $service" }
  }
  if ($Push) {
    docker push $image
    if ($LASTEXITCODE -ne 0) { throw "ECR push failed for $service" }
    Record-Push $service $repo
  }
}
$frontendRepoOverride = [Environment]::GetEnvironmentVariable('ECR_REPO_FRONTEND')
$frontendRepo = if ($frontendRepoOverride) { $frontendRepoOverride } else { "$RepositoryPrefix/frontend" }
$frontendImage = if ($Push) { "$registry/$frontendRepo`:$Tag" } else { "kls/frontend`:$Tag" }
$frontendArgs = @('--pull','--no-cache','-f','frontend/Dockerfile','-t',$frontendImage)
$frontendArgs += @('--build-arg',"VITE_AUTH_PROVIDER=$authProvider")
$maxUploadMb = if ($env:VITE_MAX_UPLOAD_MB) { $env:VITE_MAX_UPLOAD_MB } else { '25' }
$maxImageUploadMb = if ($env:VITE_MAX_IMAGE_UPLOAD_MB) { $env:VITE_MAX_IMAGE_UPLOAD_MB } else { '10' }
$frontendArgs += @('--build-arg',"VITE_MAX_UPLOAD_MB=$maxUploadMb",'--build-arg',"VITE_MAX_IMAGE_UPLOAD_MB=$maxImageUploadMb")
foreach ($name in @('VITE_COGNITO_DOMAIN','VITE_COGNITO_CLIENT_ID','VITE_COGNITO_REDIRECT_URI','VITE_COGNITO_LOGOUT_URI','VITE_COGNITO_SCOPES')) {
  $value = [Environment]::GetEnvironmentVariable($name)
  if ($value) { $frontendArgs += @('--build-arg',"$name=$value") }
}
if ($Push -and $published['frontend']) { Write-Host "Already published: $frontendImage"; Write-Host "Release tag: $Tag"; return }
Write-Host "Preparing frontend -> $frontendImage" -ForegroundColor Cyan
if ($SkipBuild) { Tag-LocalImage 'frontend' $frontendImage } else {
  docker build @frontendArgs frontend
  if ($LASTEXITCODE -ne 0) { throw 'Docker build failed for frontend' }
}
if ($Push) {
  docker push $frontendImage
  if ($LASTEXITCODE -ne 0) { throw 'ECR push failed for frontend' }
  Record-Push 'frontend' $frontendRepo
  Write-Host "Published all 9 images to $registry" -ForegroundColor Green
} else {
  Write-Host 'Built all 9 local images. Re-run with -Push only after verifying ECR repository names and AWS identity.' -ForegroundColor Green
}

} finally {
  $env:DOCKER_BUILDKIT = $previousBuildKit
}
