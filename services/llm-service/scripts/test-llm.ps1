# Live verification of the LLM service (run from anywhere). Usage:
#   .\services\llm-service\scripts\test-llm.ps1            # default http://localhost:8007
param([string]$BaseUrl = "http://localhost:8007")

$script:failed = 0
function Step([string]$Name, [scriptblock]$Body) {
    try {
        $result = & $Body
        Write-Host "[PASS] $Name" -ForegroundColor Green
        return $result
    } catch {
        Write-Host "[FAIL] $Name -> $($_.Exception.Message)" -ForegroundColor Red
        $script:failed++
    }
}
function PostJson([string]$Path, [string]$Json) {
    Invoke-RestMethod -Method Post -Uri "$BaseUrl$Path" -ContentType "application/json" -Body $Json -TimeoutSec 240
}

Step "liveness  /health" { Invoke-RestMethod "$BaseUrl/health" | Out-Null }

$status = Step "provider status (Ollama reachable + models pulled)" {
    $s = Invoke-RestMethod "$BaseUrl/v1/status"
    if (-not $s.healthy) { throw "not healthy: $($s | ConvertTo-Json -Compress)" }
    $s
}
if ($status) { $status | ConvertTo-Json -Depth 4 }

Step "readiness /ready" { Invoke-RestMethod "$BaseUrl/ready" | Out-Null }
Step "info /v1/info" { Invoke-RestMethod "$BaseUrl/v1/info" | ConvertTo-Json -Compress | Write-Host }

$gen = Step "generate (first call may take 30-60 s while the model loads)" {
    $r = PostJson "/v1/generate" '{"messages":[{"role":"user","content":"Reply with exactly: pong"}],"temperature":0,"max_tokens":50}'
    if ([string]::IsNullOrWhiteSpace($r.content)) { throw "empty content" }
    if ($r.content -match "<think>") { throw "think block leaked" }
    $r
}
if ($gen) { Write-Host "   -> $($gen.content)  (tokens: $($gen.usage.prompt_tokens)/$($gen.usage.completion_tokens))" }

$emb = Step "embed (documents + query)" {
    $r = PostJson "/v1/embed" '{"texts":["Photosynthesis converts light into energy.","Mitochondria produce ATP."],"input_type":"document"}'
    if ($r.embeddings.Count -ne 2) { throw "expected 2 vectors" }
    if ($r.dimensions -ne 768) { throw "expected 768 dims, got $($r.dimensions)" }
    $q = PostJson "/v1/embed" '{"texts":["How do plants make energy?"],"input_type":"query"}'
    if ($q.dimensions -ne 768) { throw "query embedding has wrong size" }
    $r
}
if ($emb) { Write-Host "   -> $($emb.model), $($emb.dimensions) dimensions" }

Step "streaming (SSE)" {
    $tmp = Join-Path $env:TEMP "kls-stream-body.json"
    [System.IO.File]::WriteAllText($tmp, '{"messages":[{"role":"user","content":"Count from 1 to 5."}],"temperature":0,"max_tokens":60}')
    $out = & curl.exe -sN -X POST "$BaseUrl/v1/generate/stream" -H "Content-Type: application/json" --data-binary "@$tmp"
    Remove-Item $tmp -ErrorAction SilentlyContinue
    $text = $out -join "`n"
    if ($text -notmatch '"token"') { throw "no token events: $text" }
    if ($text -notmatch '\[DONE\]') { throw "stream did not finish with [DONE]" }
    Write-Host "   -> received $((($out | Select-String '"token"').Count)) token events"
}

Step "validation returns 422 for empty messages" {
    try { PostJson "/v1/generate" '{"messages":[]}' | Out-Null; throw "expected an error" }
    catch { if ($_.Exception.Response.StatusCode.value__ -ne 422) { throw $_ } }
}

Write-Host ""
if ($script:failed -eq 0) { Write-Host "All checks passed." -ForegroundColor Green; exit 0 }
else { Write-Host "$script:failed check(s) failed." -ForegroundColor Red; exit 1 }
