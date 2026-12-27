[CmdletBinding()]
param([string]$Tag = 'cloud-v3-20261201-final', [switch]$Push, [switch]$Resume, [switch]$Preauthenticated, [switch]$AllowRoot, [switch]$SkipBuild)
$ErrorActionPreference = 'Stop'
$env:VITE_AUTH_PROVIDER = 'cognito'
$env:VITE_COGNITO_DOMAIN = 'https://ap-south-2eatr7dlho.auth.ap-south-2.amazoncognito.com'
$env:VITE_COGNITO_CLIENT_ID = '706ucnhut11rrhadd9d4v3d9ma'
$env:VITE_COGNITO_REDIRECT_URI = 'http://localhost:3000/auth/callback'
$env:VITE_COGNITO_LOGOUT_URI = 'http://localhost:3000/login'
$env:VITE_COGNITO_SCOPES = 'openid email profile'
foreach ($name in @('USER_SERVICE','DOCUMENT_SERVICE','INGESTION_SERVICE','EMBEDDING_SERVICE','RETRIEVAL_SERVICE','CONTEXT_BUILDER_SERVICE','LLM_SERVICE','CHAT_ORCHESTRATOR_SERVICE','FRONTEND')) {
  if ([Environment]::GetEnvironmentVariable("ECR_REPO_$name")) { throw "Remove ECR_REPO_$name override before publishing this fixed release." }
}
& "$PSScriptRoot/build-and-push-ecr.ps1" -Region ap-south-2 -AccountId 463556655498 -RepositoryPrefix kls -Tag $Tag -Push:$Push -Resume:$Resume -Preauthenticated:$Preauthenticated -AllowRoot:$AllowRoot -SkipBuild:$SkipBuild

