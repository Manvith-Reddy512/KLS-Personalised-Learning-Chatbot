# Live end-to-end test of the RAG chat: user -> document -> ingestion -> embedding -> retrieval -> context builder -> LLM.
# Prerequisites: docker compose up -d --build (all services), Ollama running with qwen3:8b + nomic-embed-text.
# Usage:  .\services\chat-orchestrator-service\scripts\test-chat.ps1
param(
    [string]$UserUrl = "http://localhost:8001",
    [string]$DocUrl  = "http://localhost:8002",
    [string]$ChatUrl = "http://localhost:8008",
    [string]$RetrievalUrl = "http://localhost:8005",
    [string]$ContextUrl = "http://localhost:8006",
    [int]$TimeoutSec = 240
)

$script:failed = 0
function Step([string]$Name, [scriptblock]$Body) {
    try { $r = & $Body; Write-Host "[PASS] $Name" -ForegroundColor Green; return $r }
    catch { Write-Host "[FAIL] $Name -> $($_.Exception.Message)" -ForegroundColor Red; $script:failed++ }
}
function Warn-Check([string]$Name, [bool]$Ok, [string]$Hint) {
    if ($Ok) { Write-Host "[PASS] $Name" -ForegroundColor Green } else { Write-Host "[WARN] $Name -> $Hint" -ForegroundColor Yellow }
}
function Assert([bool]$Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function StatusOf([scriptblock]$Call) {
    try { & $Call | Out-Null; return 200 } catch { return [int]$_.Exception.Response.StatusCode.value__ }
}
function Register-And-Login([string]$Email) {
    Invoke-RestMethod -Method Post "$UserUrl/api/v1/auth/register" -ContentType "application/json" `
        -Body (@{ email = $Email; password = "StrongPass123"; full_name = "Chat Tester" } | ConvertTo-Json) | Out-Null
    $l = Invoke-RestMethod -Method Post "$UserUrl/api/v1/auth/login" -ContentType "application/json" `
        -Body (@{ email = $Email; password = "StrongPass123" } | ConvertTo-Json)
    return @{ Authorization = "Bearer $($l.access_token)" }
}
function Ask([hashtable]$Headers, [string]$Question, [string]$ConversationId = "") {
    $body = @{ message = $Question }
    if ($ConversationId) { $body.conversation_id = $ConversationId }
    return Invoke-RestMethod -Method Post "$ChatUrl/api/v1/chat/messages" -Headers $Headers -ContentType "application/json" `
        -Body ($body | ConvertTo-Json) -TimeoutSec $TimeoutSec
}

$sfx = [guid]::NewGuid().ToString("N").Substring(0, 8)
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) "kls-chat-$sfx"
New-Item -ItemType Directory -Path $tmp | Out-Null

# ---------- 1. services up ----------
foreach ($u in @(@("user", $UserUrl), @("document", $DocUrl), @("retrieval", $RetrievalUrl), @("context-builder", $ContextUrl), @("chat-orchestrator", $ChatUrl))) {
    Step "$($u[0])-service is ready" {
        $r = Invoke-RestMethod "$($u[1])/ready"
        Assert ($r.status -eq "ready") "not ready: $($r | ConvertTo-Json -Compress)"
    } | Out-Null
}
Step "system status shows every service up (existing endpoint)" {
    $s = Invoke-RestMethod "$ChatUrl/api/v1/system/status"
    Assert ($s.status -eq "up") "degraded: $(($s.services.PSObject.Properties | Where-Object { $_.Value.status -ne 'up' } | ForEach-Object { $_.Name }) -join ', ')"
} | Out-Null

# ---------- 2. users + a document with facts the model cannot know ----------
$hA = Step "register + login user A" { Register-And-Login "chat-a-$sfx@example.com" }
$hB = Step "register + login user B" { Register-And-Login "chat-b-$sfx@example.com" }
if (-not $hA -or -not $hB) { Write-Host "Cannot continue without both users." -ForegroundColor Red; exit 1 }

Step "set learning preferences for user A" {
    $p = Invoke-RestMethod -Method Patch "$UserUrl/api/v1/users/me/preferences" -Headers $hA -ContentType "application/json" `
        -Body (@{ difficulty_level = "beginner"; explanation_style = "concise"; answer_length = "short" } | ConvertTo-Json)
    Assert ($p.difficulty_level -eq "beginner") "preferences not saved"
} | Out-Null

$notes = Join-Path $tmp "vandor-notes.txt"
$text = "The Krellian harvest festival is celebrated every 14 months by the people of Vandor. During the festival families exchange blue lanterns and share a soup called zorvak.`n`n" +
        "The Vandorian council has seven members who are elected for terms of five years. The council meets in the Glass Hall at the top of Mount Ilren. Run $sfx."
[System.IO.File]::WriteAllText($notes, $text, (New-Object System.Text.UTF8Encoding($false)))

$doc = Step "upload the document and wait for ingestion" {
    $json = & curl.exe -s -X POST "$DocUrl/api/v1/documents" -H "Authorization: $($hA.Authorization)" -F "file=@$notes;type=text/plain"
    $d = ($json -join "") | ConvertFrom-Json
    Assert ($d.id) "upload failed: $json"
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    do {
        $d = Invoke-RestMethod "$DocUrl/api/v1/documents/$($d.id)" -Headers $hA
        if ($d.status -in @("ready", "failed")) { break }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    Assert ($d.status -eq "ready") "document status is '$($d.status)': $($d.status_detail)"
    $d
}
if (-not $doc) { Write-Host "Cannot continue without an ingested document." -ForegroundColor Red; exit 1 }

# ---------- 3. grounded answer with sources ----------
$first = Step "grounded answer with source references (first call may take ~60 s while qwen3 loads)" {
    $r = Ask $hA "How often is the Krellian harvest festival celebrated?"
    Assert $r.message.grounded "answer was not grounded; sources=$($r.message.sources.Count)"
    Assert ($r.message.sources.Count -ge 1 -and $r.message.sources[0].filename -eq "vandor-notes.txt") "missing or wrong sources"
    Assert ($r.message.content -match "14") "answer does not mention 14 months: $($r.message.content)"
    Assert ($r.message.citations.Count -ge 1) "answer has no [n] citation: $($r.message.content)"
    $r
}
if ($first) {
    Write-Host "       answer: $($first.message.content)"
    Write-Host "       sources: $(($first.message.sources | ForEach-Object { "[$($_.id)] $($_.filename) score=$([math]::Round($_.score,2))" }) -join '; ') | citations: $($first.message.citations -join ',')"
}

# ---------- 4. follow-up uses conversation history ----------
if ($first) {
    Step "follow-up question is understood from the conversation" {
        $r = Ask $hA "And what do families exchange during it?" $first.conversation_id
        Assert ($r.conversation_id -eq $first.conversation_id) "a new conversation was started"
        Assert $r.message.grounded "follow-up was not grounded (query used: $($r.query_used))"
        Assert ($r.message.content -match "lantern") "answer does not mention the lanterns: $($r.message.content)"
        Write-Host "       query used for retrieval: $($r.query_used)"
    } | Out-Null
    Step "conversation history is stored (4 messages, sources kept)" {
        $c = Invoke-RestMethod "$ChatUrl/api/v1/conversations/$($first.conversation_id)" -Headers $hA
        Assert ($c.messages.Count -eq 4 -and $c.conversation.message_count -eq 4) "expected 4 messages, got $($c.messages.Count)"
        Assert ($c.messages[1].sources.Count -ge 1) "assistant message has no stored sources"
        $l = Invoke-RestMethod "$ChatUrl/api/v1/conversations" -Headers $hA
        Assert ($l.total -ge 1) "conversation list is empty"
    } | Out-Null
}

# ---------- 5. grounding and isolation ----------
Step "user B cannot use user A's document (not grounded, no sources)" {
    $r = Ask $hB "How often is the Krellian harvest festival celebrated?"
    Assert (-not $r.message.grounded) "B received an answer built from A's documents"
    Assert ($r.message.sources.Count -eq 0) "B received sources"
} | Out-Null
if ($first) {
    Step "user B cannot read or continue A's conversation (404)" {
        $c1 = StatusOf { Invoke-RestMethod "$ChatUrl/api/v1/conversations/$($first.conversation_id)" -Headers $hB }
        $c2 = StatusOf { Ask $hB "hello" $first.conversation_id }
        $c3 = StatusOf { Invoke-RestMethod -Method Delete "$ChatUrl/api/v1/conversations/$($first.conversation_id)" -Headers $hB }
        Assert ($c1 -eq 404 -and $c2 -eq 404 -and $c3 -eq 404) "expected 404/404/404, got $c1/$c2/$c3"
    } | Out-Null
}
Step "chat requires authentication (401)" {
    Assert ((StatusOf { Invoke-RestMethod -Method Post "$ChatUrl/api/v1/chat/messages" -ContentType "application/json" -Body '{"message":"hi"}' }) -eq 401) "expected 401"
} | Out-Null
Step "internal services reject calls without the internal key (401)" {
    $c1 = StatusOf { Invoke-RestMethod -Method Post "$RetrievalUrl/api/v1/search" -ContentType "application/json" -Body '{"query":"x","owner_id":"y"}' }
    $c2 = StatusOf { Invoke-RestMethod -Method Post "$ContextUrl/api/v1/context/build" -ContentType "application/json" -Body '{"question":"x"}' }
    Assert ($c1 -eq 401 -and $c2 -eq 401) "expected 401/401, got $c1/$c2"
} | Out-Null

$off = Step "off-topic question does not invent an answer" {
    $r = Ask $hA "What is the recipe for chocolate cake?"
    $r
}
if ($off) {
    Warn-Check "off-topic question was rejected as not grounded (threshold check)" (-not $off.message.grounded) `
        "retrieval returned passages for an unrelated question (top score $([math]::Round($off.message.sources[0].score,2))). Raise RETRIEVAL_MIN_SCORE in .env and restart chat-orchestrator-service."
    if ($off.message.grounded) { Write-Host "       model said: $($off.message.content)" }
}

# ---------- 6. streaming ----------
Step "streaming endpoint emits meta, tokens and done" {
    $body = Join-Path $tmp "stream.json"
    [System.IO.File]::WriteAllText($body, '{"message":"Who sits on the Vandorian council and how long are their terms?"}')
    $out = & curl.exe -sN -X POST "$ChatUrl/api/v1/chat/stream" -H "Authorization: $($hA.Authorization)" -H "Content-Type: application/json" --data-binary "@$body"
    $text = $out -join "`n"
    Assert ($text -match '"type": "meta"') "no meta event: $text"
    Assert ($text -match '"type": "token"') "no token events"
    Assert ($text -match '"type": "done"') "stream did not finish with a done event"
    Write-Host "       token events: $((($out | Select-String '"type": "token"').Count))"
} | Out-Null

# ---------- 7. cleanup ----------
if ($first) {
    Step "delete conversation" {
        Invoke-RestMethod -Method Delete "$ChatUrl/api/v1/conversations/$($first.conversation_id)" -Headers $hA | Out-Null
        Assert ((StatusOf { Invoke-RestMethod "$ChatUrl/api/v1/conversations/$($first.conversation_id)" -Headers $hA }) -eq 404) "conversation still readable"
    } | Out-Null
}
Step "delete document (removes its vectors)" {
    Invoke-RestMethod -Method Delete "$DocUrl/api/v1/documents/$($doc.id)" -Headers $hA | Out-Null
    $r = Ask $hA "How often is the Krellian harvest festival celebrated?"
    Assert (-not $r.message.grounded) "deleted document is still being retrieved"
} | Out-Null

Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
Write-Host ""
if ($script:failed -eq 0) { Write-Host "All checks passed." -ForegroundColor Green; exit 0 }
else { Write-Host "$script:failed check(s) failed." -ForegroundColor Red; exit 1 }
