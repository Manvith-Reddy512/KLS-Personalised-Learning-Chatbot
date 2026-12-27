$ErrorActionPreference = 'Stop'
$base = 'http://localhost:3000'
foreach ($path in @('/','/auth/callback','/login')) {
  $r = Invoke-WebRequest -UseBasicParsing -Uri "$base$path" -TimeoutSec 20
  if ($r.StatusCode -ne 200 -or $r.Content -notmatch '<html') { throw "Frontend smoke failed: $path" }
}
Write-Host 'Frontend routes reachable. This does not test Cognito or authenticated APIs; complete browser checklist in CLOUD-PHASE3.md.'
