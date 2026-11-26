$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONIOENCODING = 'utf-8'

# 1) 确保 PostgreSQL 在跑
& (Join-Path $PSScriptRoot 'start-pg.ps1')

# 2) 确保前端已构建（web/ 下要有 assets）
$webIndex = Join-Path $root 'web\index.html'
if (-not (Test-Path $webIndex)) {
    Write-Host "[WEB] 未发现构建产物，正在构建 React 前端…"
    Push-Location (Join-Path $root 'webapp')
    npm install --no-audit --no-fund
    npm run build
    Pop-Location
}

# 3) 选解释器
$candidates = @('E:\anaconda\python.exe', (Join-Path $root '..\interview_agent\.venv\Scripts\python.exe'))
$py = 'python'
foreach ($c in $candidates) { if (Test-Path $c) { $py = $c; break } }

Write-Host "[PM-Agent] 解释器: $py"
Write-Host "[PM-Agent] 地址: http://127.0.0.1:8765"
Write-Host "[PM-Agent] Ctrl+C 停止"
& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --log-level info
