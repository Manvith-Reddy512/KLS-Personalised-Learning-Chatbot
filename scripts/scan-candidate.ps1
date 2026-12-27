[CmdletBinding()]
param([string]$Tag = 'local-v3-candidate-20261201', [string]$UserTag = 'local-v3-candidate-20261201-r2', [switch]$ReuseBackendReports, [string]$FrontendImage = '')
$ErrorActionPreference = 'Stop'
$reportDirectory = Join-Path $PSScriptRoot '../docs/security'
New-Item -ItemType Directory -Path $reportDirectory -Force | Out-Null
$inventory = @()
$findings = @()
$previousInventory = if ($ReuseBackendReports) { Get-Content (Join-Path $reportDirectory 'candidate-images.json') -Raw | ConvertFrom-Json } else { @() }
foreach ($service in @('user-service','document-service','ingestion-service','embedding-service','retrieval-service','context-builder-service','llm-service','chat-orchestrator-service','frontend')) {
    $selectedTag = if ($service -eq 'user-service') { $UserTag } else { $Tag }
    $image = "kls3/${service}:$selectedTag"
    if ($service -eq 'frontend' -and $FrontendImage) { $image = $FrontendImage }
    $raw = docker image inspect $image
    if ($LASTEXITCODE -ne 0) { throw "Missing candidate image: $image" }
    $metadata = ($raw | ConvertFrom-Json)[0]
    $inventory += @{service=$service;image=$image;id=$metadata.Id;os=$metadata.Os;architecture=$metadata.Architecture}
    $reportPath = Join-Path $reportDirectory "$service.sarif.json"
    $previous = @($previousInventory | Where-Object { $_.service -eq $service })
    if ($ReuseBackendReports -and $service -ne 'frontend' -and $previous.Count -eq 1 -and $previous[0].id -eq $metadata.Id -and (Test-Path -LiteralPath $reportPath)) {
        Write-Host "Reusing raw report for unchanged image ID: $service"
    } else {
        docker scout cves --format sarif --only-severity 'critical,high' --output $reportPath "local://$image"
        if ($LASTEXITCODE -ne 0) { throw "Image scanning failed: $image" }
    }
    $report = Get-Content -LiteralPath $reportPath -Raw | ConvertFrom-Json
    foreach ($run in $report.runs) {
        foreach ($rule in $run.tool.driver.rules) {
            $findings += @{service=$service;imageId=$metadata.Id;cve=$rule.id;severity=$rule.properties.cvssV3_severity;fixedVersion=$rule.properties.fixed_version;packages=$rule.properties.purls}
        }
    }
    Write-Host "Scanned $service"
}
$inventory | ConvertTo-Json -Depth 10 | Set-Content (Join-Path $reportDirectory 'candidate-images.json') -Encoding UTF8
ConvertTo-Json -InputObject @($findings) -Depth 10 | Set-Content (Join-Path $reportDirectory 'high-critical-findings.json') -Encoding UTF8
Write-Host "High/critical scanner findings: $($findings.Count). Vendor adjudication is recorded separately; no suppression applied."
if ($findings.Count -gt 0) { exit 2 }
