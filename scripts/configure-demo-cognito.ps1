[CmdletBinding()]
param([switch]$Apply)
$ErrorActionPreference = 'Stop'
$pool = 'ap-south-2_EATr7dLho'
$client = '706ucnhut11rrhadd9d4v3d9ma'
$raw = aws cognito-idp describe-user-pool-client --region ap-south-2 --user-pool-id $pool --client-id $client --output json
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect Cognito app client' }
$current = ($raw | ConvertFrom-Json).UserPoolClient
$skeleton = aws cognito-idp update-user-pool-client --generate-cli-skeleton input
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect update input schema' }
$allowed = ($skeleton | ConvertFrom-Json).PSObject.Properties.Name
$update = @{}
foreach ($property in $current.PSObject.Properties) {
    if ($allowed -contains $property.Name) { $update[$property.Name] = $property.Value }
}
$update.UserPoolId = $pool
$update.ClientId = $client
$update.CallbackURLs = @(@($current.CallbackURLs) + 'http://localhost:3000/auth/callback' | Select-Object -Unique)
$update.LogoutURLs = @(@($current.LogoutURLs) + 'http://localhost:3000/login' | Where-Object { $_ } | Select-Object -Unique)
Write-Host "Callback URLs: $($update.CallbackURLs -join ', ')"
Write-Host "Logout URLs: $($update.LogoutURLs -join ', ')"
if (-not $Apply) { Write-Host 'Preview only. Use -Apply to update the existing client while preserving its other supported settings.'; return }
$temporary = [IO.Path]::GetTempFileName()
try {
    [IO.File]::WriteAllText($temporary, ($update | ConvertTo-Json -Depth 20), [Text.UTF8Encoding]::new($false))
    aws cognito-idp update-user-pool-client --region ap-south-2 --cli-input-json "file://$temporary" --query 'UserPoolClient.{Callbacks:CallbackURLs,Logout:LogoutURLs}' --output json
    if ($LASTEXITCODE -ne 0) { throw 'Cognito app client update failed' }
} finally { Remove-Item -LiteralPath $temporary -Force }
