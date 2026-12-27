param([Parameter(Mandatory=$true)][string]$Context)
$ErrorActionPreference = 'Stop'
if ($Context -notmatch '^arn:aws:eks:ap-south-2:463556655498:cluster/.+$') { throw 'Wrong context' }
foreach ($name in @('redis','qdrant','ollama')) {
  kubectl --context $Context -n kls3 rollout status "statefulset/$name" --timeout=30m
  if ($LASTEXITCODE -ne 0) { throw "StatefulSet $name not ready" }
}
foreach ($name in @('user-service','document-service','ingestion-service','embedding-service','retrieval-service','context-builder-service','llm-service','chat-orchestrator-service','frontend')) {
  kubectl --context $Context -n kls3 rollout status "deployment/$name" --timeout=10m
  if ($LASTEXITCODE -ne 0) { throw "Deployment $name not ready" }
}
foreach ($name in @('redis-data-redis-0','qdrant-data-qdrant-0','ollama-data-ollama-0')) {
  $phase = kubectl --context $Context -n kls3 get pvc $name -o jsonpath='{.status.phase}'
  if ($LASTEXITCODE -ne 0 -or $phase -ne 'Bound') { throw "PVC $name not bound" }
}
foreach ($model in @('qwen3:1.7b','nomic-embed-text')) {
  kubectl --context $Context -n kls3 exec ollama-0 -- ollama show $model
  if ($LASTEXITCODE -ne 0) { throw "Missing model $model" }
}
kubectl --context $Context -n kls3 get pods -o wide
if ($LASTEXITCODE -ne 0) { throw 'Pod listing failed' }
Get-Content -Raw (Join-Path $PSScriptRoot 'check-ollama-inference.py') | kubectl --context $Context -n kls3 exec -i deployment/llm-service -- python -
if ($LASTEXITCODE -ne 0) { throw 'Ollama generation/embedding inference failed' }
Write-Host 'Rollouts, PVCs, models and direct Ollama inference passed. Application, browser and live AWS integration tests remain mandatory.'
