param([Parameter(Mandatory=$true)][string]$Context)
$ErrorActionPreference = 'Stop'
if ($Context -notmatch '^arn:aws:eks:ap-south-2:463556655498:cluster/.+$') { throw 'Wrong context' }
function CpuMilli($q) { if ($q -match '^(\d+)m$') { return [double]$Matches[1] }; return 1000*[double]$q }
function MemMi($q) { if ($q -match '^(\d+)Ki$') { return [double]$Matches[1]/1024 }; if ($q -match '^(\d+)Mi$') { return [double]$Matches[1] }; if ($q -match '^(\d+)Gi$') { return 1024*[double]$Matches[1] }; return [double]$q/1048576 }
foreach ($group in @('app','ollama')) {
  $raw = kubectl --context $Context get nodes -l "kls-workload=$group" -o json
  if ($LASTEXITCODE -ne 0) { throw 'Node lookup failed' }
  $nodes = ($raw | ConvertFrom-Json).items
  $eligible = @($nodes | Where-Object { -not $_.spec.unschedulable -and @($_.status.conditions | Where-Object { $_.type -eq 'Ready' -and $_.status -eq 'True' }).Count -gt 0 })
  $expected = if ($group -eq 'app') { 2 } else { 1 }
  if ($eligible.Count -ne $expected) { throw "Expected $expected Ready schedulable $group nodes" }
  foreach ($node in $eligible) {
  $taints = @($node.spec.taints | Where-Object { $_.effect -in @('NoSchedule','NoExecute') })
  if ($group -eq 'app' -and $taints.Count -ne 0) { throw 'Application node has blocking taints' }
  if ($group -eq 'ollama' -and ($taints.Count -ne 1 -or $taints[0].key -ne 'kls-workload' -or $taints[0].value -ne 'ollama' -or $taints[0].effect -ne 'NoSchedule')) { throw 'Ollama taint mismatch' }
  if ($node.metadata.labels.'kubernetes.io/arch' -ne 'amd64') { throw 'Expected amd64 node' }
  $cpu = CpuMilli $node.status.allocatable.cpu
  $mem = MemMi $node.status.allocatable.memory
  # Conservative minimum allocatable including headroom for system pods; not a scheduler simulation.
  $minCpu = if ($group -eq 'app') { 1500 } else { 1500 }
  $minMem = if ($group -eq 'app') { 4096 } else { 6144 }
  if ($cpu -lt $minCpu -or $mem -lt $minMem) { throw "Insufficient allocatable capacity on $group node" }
  kubectl --context $Context describe node $node.metadata.name
  if ($LASTEXITCODE -ne 0) { throw 'Node describe failed' }
  }
}
Write-Host 'Node labels, taints and minimum allocatable capacity passed. Review Allocated resources above for existing workload headroom.'
