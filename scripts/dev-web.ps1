# 前端开发模式：热更新，接口代理到 8765
# 生产用：在 webapp 里 npm run build，产物直接输出到 ../web，由 FastAPI 托管
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path (Split-Path -Parent $PSScriptRoot) 'webapp')
if (-not (Test-Path 'node_modules')) { npm install --no-audit --no-fund }
Write-Host "[WEB-DEV] http://127.0.0.1:5173  (API 代理 -> 8765)"
npm run dev
