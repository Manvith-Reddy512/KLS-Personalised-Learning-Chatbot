# Live end-to-end test of document-service + ingestion-service + embedding-service (+ user-service, llm-service, Qdrant).
# Prerequisites: docker compose up -d --build   (and Ollama running with qwen3:8b + nomic-embed-text)
# Usage:  .\services\ingestion-service\scripts\test-pipeline.ps1
param(
    [string]$UserUrl   = "http://localhost:8001",
    [string]$DocUrl    = "http://localhost:8002",
    [string]$IngestUrl = "http://localhost:8003",
    [string]$EmbedUrl  = "http://localhost:8004",
    [string]$QdrantUrl = "http://localhost:6333",
    [string]$InternalKey = "dev-internal-key-change-me",
    [int]$TimeoutSec = 240
)

$PdfBase64 = "JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFs0IDAgUiA2IDAgUl0gL0NvdW50IDIgPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL0ZvbnQgL1N1YnR5cGUgL1R5cGUxIC9CYXNlRm9udCAvSGVsdmV0aWNhID4+CmVuZG9iago0IDAgb2JqCjw8IC9UeXBlIC9QYWdlIC9QYXJlbnQgMiAwIFIgL01lZGlhQm94IFswIDAgNjEyIDc5Ml0gL0NvbnRlbnRzIDUgMCBSIC9SZXNvdXJjZXMgPDwgL0ZvbnQgPDwgL0YxIDMgMCBSID4+ID4+ID4+CmVuZG9iago1IDAgb2JqCjw8IC9MZW5ndGggMTE5ID4+CnN0cmVhbQpCVCAvRjEgMTIgVGYgNzIgNzIwIFRkIChWb2xjYW5vZXMgZXJ1cHQgd2hlbiBtYWdtYSByaXNlcyB0aHJvdWdoIHRoZSBFYXJ0aCdzIGNydXN0IGFuZCByZWxlYXNlcyBob3QgZ2FzIGFuZCBhc2guKSBUaiBFVAplbmRzdHJlYW0KZW5kb2JqCjYgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCA2MTIgNzkyXSAvQ29udGVudHMgNyAwIFIgL1Jlc291cmNlcyA8PCAvRm9udCA8PCAvRjEgMyAwIFIgPj4gPj4gPj4KZW5kb2JqCjcgMCBvYmoKPDwgL0xlbmd0aCAxMTYgPj4Kc3RyZWFtCkJUIC9GMSAxMiBUZiA3MiA3MjAgVGQgKE9jZWFuIHRpZGVzIGFyZSBjYXVzZWQgYnkgdGhlIGdyYXZpdGF0aW9uYWwgcHVsbCBvZiB0aGUgbW9vbiBhbmQgdGhlIHN1biBvbiB0aGUgc2Vhcy4pIFRqIEVUCmVuZHN0cmVhbQplbmRvYmoKeHJlZgowIDgKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDA5IDAwMDAwIG4gCjAwMDAwMDAwNTggMDAwMDAgbiAKMDAwMDAwMDEyMSAwMDAwMCBuIAowMDAwMDAwMTkxIDAwMDAwIG4gCjAwMDAwMDAzMTcgMDAwMDAgbiAKMDAwMDAwMDQ4NyAwMDAwMCBuIAowMDAwMDAwNjEzIDAwMDAwIG4gCnRyYWlsZXIKPDwgL1NpemUgOCAvUm9vdCAxIDAgUiA+PgpzdGFydHhyZWYKNzgwCiUlRU9G"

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
function Assert([bool]$Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function StatusOf([scriptblock]$Call) {
    try { & $Call | Out-Null; return 200 } catch { return [int]$_.Exception.Response.StatusCode.value__ }
}

Add-Type -AssemblyName System.IO.Compression
function New-ZipFile([string]$Path, [hashtable]$Entries) {
    $fs = [System.IO.File]::Open($Path, [System.IO.FileMode]::Create)
    $zip = New-Object System.IO.Compression.ZipArchive($fs, [System.IO.Compression.ZipArchiveMode]::Create)
    foreach ($name in $Entries.Keys) {
        $entry = $zip.CreateEntry($name)
        $writer = New-Object System.IO.StreamWriter($entry.Open(), (New-Object System.Text.UTF8Encoding($false)))
        $writer.Write($Entries[$name])
        $writer.Dispose()
    }
    $zip.Dispose(); $fs.Dispose()
}

# ---------- build test files ----------
$sfx = [guid]::NewGuid().ToString("N").Substring(0, 8)
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) "kls-$sfx"
New-Item -ItemType Directory -Path $tmp | Out-Null
$txtPath, $pdfPath, $docxPath, $pptxPath, $exePath = "notes.txt", "geo.pdf", "essay.docx", "deck.pptx", "bad.exe" | ForEach-Object { Join-Path $tmp $_ }

$txtContent = "Photosynthesis happens in the chloroplasts of plant cells, where sunlight, water and carbon dioxide are turned into glucose and oxygen.`n`n" +
              "The French Revolution began in 1789 and transformed the political structure of France. Run $sfx."
[System.IO.File]::WriteAllText($txtPath, $txtContent, (New-Object System.Text.UTF8Encoding($false)))
[System.IO.File]::WriteAllBytes($pdfPath, [Convert]::FromBase64String($PdfBase64))
[System.IO.File]::WriteAllBytes($exePath, [byte[]](77, 90, 144, 0, 3, 0))

$w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
New-ZipFile $docxPath @{ "word/document.xml" =
    "<?xml version=""1.0""?><w:document $w><w:body><w:p><w:r><w:t>Newton's first law says an object at rest stays at rest unless a force acts on it.</w:t></w:r></w:p>" +
    "<w:p><w:r><w:t>The second law states that force equals mass times acceleration. Run $sfx.</w:t></w:r></w:p></w:body></w:document>" }
$pa = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
New-ZipFile $pptxPath @{
    "ppt/presentation.xml" = '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    "ppt/slides/slide1.xml" = "<p:sld $pa><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Thermodynamics</a:t></a:r></a:p><a:p><a:r><a:t>Entropy always increases in an isolated system. Run $sfx.</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>" }

# ---------- helpers ----------
$ih = @{ "X-Internal-Key" = $InternalKey }
function Upload([string]$Path, [string]$Mime, [string[]]$Extra = @()) {
    $json = & curl.exe -s -X POST "$DocUrl/api/v1/documents" -H "Authorization: Bearer $script:token" -F "file=@$Path;type=$Mime" @Extra
    return ($json -join "") | ConvertFrom-Json
}
function Wait-Document([string]$Id) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    do {
        $d = Invoke-RestMethod "$DocUrl/api/v1/documents/$Id" -Headers $script:h
        if ($d.status -in @("ready", "failed")) { return $d }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    throw "timed out waiting for document $Id (last status: $($d.status))"
}
function Search-Top([string]$Question, [string]$DocId) {
    $q = Invoke-RestMethod -Method Post "$EmbedUrl/api/v1/embeddings" -Headers $ih -ContentType "application/json" `
        -Body (@{ texts = @($Question); input_type = "query" } | ConvertTo-Json)
    Assert ($q.dimensions -eq 768 -and $q.embeddings[0].Count -eq 768) "query embedding is not 768-dimensional"
    $coll = (Invoke-RestMethod "$EmbedUrl/api/v1/collection" -Headers $ih).collection
    $body = @{ vector = $q.embeddings[0]; limit = 1; with_payload = $true
               filter = @{ must = @(@{ key = "document_id"; match = @{ value = $DocId } }) } } | ConvertTo-Json -Depth 10 -Compress
    $r = Invoke-RestMethod -Method Post "$QdrantUrl/collections/$coll/points/search" -ContentType "application/json" -Body $body
    return $r.result[0].payload
}
function Count-Vectors([string]$DocId) {
    $coll = (Invoke-RestMethod "$EmbedUrl/api/v1/collection" -Headers $ih).collection
    $body = @{ exact = $true; filter = @{ must = @(@{ key = "document_id"; match = @{ value = $DocId } }) } } | ConvertTo-Json -Depth 10 -Compress
    return (Invoke-RestMethod -Method Post "$QdrantUrl/collections/$coll/points/count" -ContentType "application/json" -Body $body).result.count
}

# ---------- 1. services up ----------
foreach ($svc in @(@("user", $UserUrl), @("document", $DocUrl), @("ingestion", $IngestUrl), @("embedding", $EmbedUrl))) {
    Step "$($svc[0])-service is ready" {
        $r = Invoke-RestMethod "$($svc[1])/ready"
        Assert ($r.status -eq "ready") "not ready: $($r | ConvertTo-Json -Compress)"
    } | Out-Null
}

# ---------- 2. account ----------
$email = "pipeline-$sfx@example.com"; $password = "StrongPass123"
Step "register + login" {
    Invoke-RestMethod -Method Post "$UserUrl/api/v1/auth/register" -ContentType "application/json" `
        -Body (@{ email = $email; password = $password; full_name = "Pipeline Tester" } | ConvertTo-Json) | Out-Null
    $login = Invoke-RestMethod -Method Post "$UserUrl/api/v1/auth/login" -ContentType "application/json" `
        -Body (@{ email = $email; password = $password } | ConvertTo-Json)
    $script:token = $login.access_token
    $script:h = @{ Authorization = "Bearer $($script:token)" }
} | Out-Null
if (-not $script:token) { Write-Host "Cannot continue without a token." -ForegroundColor Red; exit 1 }

# ---------- 3. validation ----------
Step "upload without a token is rejected (401)" {
    $code = & curl.exe -s -o NUL -w "%{http_code}" -X POST "$DocUrl/api/v1/documents" -F "file=@$txtPath"
    Assert ($code -eq "401") "expected 401, got $code"
} | Out-Null
Step "unsupported file type is rejected (415)" {
    $code = & curl.exe -s -o NUL -w "%{http_code}" -X POST "$DocUrl/api/v1/documents" -H "Authorization: Bearer $script:token" -F "file=@$exePath"
    Assert ($code -eq "415") "expected 415, got $code"
} | Out-Null
Step "internal endpoints reject missing key (401)" {
    $c1 = StatusOf { Invoke-RestMethod -Method Post "$IngestUrl/api/v1/jobs" -ContentType "application/json" -Body "{}" }
    $c2 = StatusOf { Invoke-RestMethod "$EmbedUrl/api/v1/collection" }
    Assert ($c1 -eq 401 -and $c2 -eq 401) "expected 401/401, got $c1/$c2"
} | Out-Null

# ---------- 4. upload + ingest every supported type ----------
$files = @(
    @{ name = "TXT";  path = $txtPath;  mime = "text/plain"; extra = @("-F", "title=Biology and history notes", "-F", "tags=bio, history") },
    @{ name = "PDF";  path = $pdfPath;  mime = "application/pdf"; extra = @() },
    @{ name = "DOCX"; path = $docxPath; mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"; extra = @() },
    @{ name = "PPTX"; path = $pptxPath; mime = "application/vnd.openxmlformats-officedocument.presentationml.presentation"; extra = @() }
)
$docs = @{}
foreach ($f in $files) {
    $doc = Step "upload $($f.name)" {
        $d = Upload $f.path $f.mime $f.extra
        Assert ($d.id) "no document id returned: $($d | ConvertTo-Json -Compress)"
        Assert ($d.status -in @("queued", "processing", "ready")) "unexpected status '$($d.status)': $($d.status_detail)"
        $d
    }
    if ($doc) {
        $docs[$f.name] = $doc
        $ready = Step "$($f.name) ingestion finishes (extract, chunk, embed)" {
            $r = Wait-Document $doc.id
            Assert ($r.status -eq "ready") "status=$($r.status): $($r.status_detail)"
            Assert ($r.chunk_count -gt 0) "no chunks were created"
            $r
        }
        if ($ready) { Write-Host "       chunks=$($ready.chunk_count) pages=$($ready.page_count)" }
    }
}

# ---------- 5. results ----------
if ($docs["PDF"]) {
    Step "PDF reports 2 pages" { Assert ((Wait-Document $docs["PDF"].id).page_count -eq 2) "page_count is not 2" } | Out-Null
    Step "semantic search finds PDF page 2 (tides)" {
        $p = Search-Top "What makes the ocean tides rise and fall?" $docs["PDF"].id
        Assert ($p.page -eq 2) "top hit was page $($p.page): $($p.text)"
        Assert ($p.filename -eq "geo.pdf") "wrong filename in payload"
    } | Out-Null
}
if ($docs["TXT"]) {
    Step "semantic search finds the photosynthesis passage" {
        $p = Search-Top "How do plants turn sunlight into sugar?" $docs["TXT"].id
        Assert ($p.text -match "chloroplast") "top hit: $($p.text)"
    } | Out-Null
    Step "ingestion job record is completed" {
        $jobs = Invoke-RestMethod "$IngestUrl/api/v1/jobs?document_id=$($docs['TXT'].id)" -Headers $ih
        Assert ($jobs[0].status -eq "completed" -and $jobs[0].stats.chunks -gt 0) "job: $($jobs[0] | ConvertTo-Json -Compress)"
    } | Out-Null
    Step "duplicate upload is rejected (409)" {
        $code = & curl.exe -s -o NUL -w "%{http_code}" -X POST "$DocUrl/api/v1/documents" -H "Authorization: Bearer $script:token" -F "file=@$txtPath"
        Assert ($code -eq "409") "expected 409, got $code"
    } | Out-Null
    Step "download returns the original bytes" {
        $dl = Join-Path $tmp "download.txt"
        & curl.exe -s -o $dl -H "Authorization: Bearer $script:token" "$DocUrl/api/v1/documents/$($docs['TXT'].id)/download"
        $same = (Get-FileHash $dl).Hash -eq (Get-FileHash $txtPath).Hash
        Assert $same "downloaded file differs from the original"
    } | Out-Null
    Step "update metadata" {
        $r = Invoke-RestMethod -Method Patch "$DocUrl/api/v1/documents/$($docs['TXT'].id)" -Headers $script:h -ContentType "application/json" `
            -Body (@{ title = "Renamed notes"; tags = @("science", "history") } | ConvertTo-Json)
        Assert ($r.title -eq "Renamed notes" -and $r.tags.Count -eq 2) "metadata not updated"
    } | Out-Null
    Step "re-ingest replaces vectors (no duplicates)" {
        $before = Count-Vectors $docs["TXT"].id
        Invoke-RestMethod -Method Post "$DocUrl/api/v1/documents/$($docs['TXT'].id)/ingest" -Headers $script:h | Out-Null
        Start-Sleep -Seconds 1
        $r = Wait-Document $docs["TXT"].id
        Assert ($r.status -eq "ready") "status=$($r.status)"
        Assert ((Count-Vectors $docs["TXT"].id) -eq $before) "vector count changed after re-index"
    } | Out-Null
}
Step "list documents shows everything uploaded" {
    $l = Invoke-RestMethod "$DocUrl/api/v1/documents?limit=10" -Headers $script:h
    Assert ($l.total -eq $docs.Count) "expected $($docs.Count) documents, got $($l.total)"
} | Out-Null

# ---------- 6. delete ----------
foreach ($name in $docs.Keys) {
    $id = $docs[$name].id
    Step "delete $name removes record and vectors" {
        Invoke-RestMethod -Method Delete "$DocUrl/api/v1/documents/$id" -Headers $script:h | Out-Null
        Assert ((StatusOf { Invoke-RestMethod "$DocUrl/api/v1/documents/$id" -Headers $script:h }) -eq 404) "document still readable"
        Assert ((Count-Vectors $id) -eq 0) "vectors remain in Qdrant"
    } | Out-Null
}

Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
Write-Host ""
if ($script:failed -eq 0) { Write-Host "All checks passed." -ForegroundColor Green; exit 0 }
else { Write-Host "$script:failed check(s) failed." -ForegroundColor Red; exit 1 }
