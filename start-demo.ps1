# PM Agent 一键启动
#
# 做三件事：
#   1. PostgreSQL 没跑就跑起来
#   2. 后端没跑就跑起来
#   3. 等健康检查通过后，自动打开浏览器
#
# 幂等：已经在跑的服务不会重复启动。

$ErrorActionPreference = 'Continue'

$Root   = $PSScriptRoot
$Py     = 'E:\anaconda\python.exe'
$PgBin  = 'E:\pgsql\bin\postgres.exe'
$PgData = 'E:\pgdata'
$PgPort = 5433
$Port   = 8765
$Url    = "http://127.0.0.1:$Port"

function Test-Port([int]$p) {
    return [bool](Get-NetTCPConnection -State Listen -LocalPort $p -ErrorAction SilentlyContinue)
}

function Wait-Healthy([int]$seconds = 60) {
    for ($i = 0; $i -lt $seconds; $i += 2) {
        try {
            $h = Invoke-RestMethod "$Url/api/health" -TimeoutSec 5 -ErrorAction Stop
            if ($h.ok) { return $true }
        } catch { }
        Start-Sleep -Seconds 2
    }
    return $false
}

Write-Host ''
Write-Host '==========================================' -ForegroundColor Cyan
Write-Host '   PM Agent  一键启动' -ForegroundColor Cyan
Write-Host '==========================================' -ForegroundColor Cyan
Write-Host ''

# ---------- 0. 清掉代理，避免本地回环被拦 ----------
$env:no_proxy = $null
$env:NO_PROXY = $null
$env:PYTHONIOENCODING = 'utf-8'
$env:HF_ENDPOINT = 'https://hf-mirror.com'

# ---------- 1. PostgreSQL ----------
if (Test-Port $PgPort) {
    Write-Host "[1/3] PostgreSQL 已在运行 (端口 $PgPort)" -ForegroundColor Green
} else {
    Write-Host "[1/3] 启动 PostgreSQL ..." -ForegroundColor Yellow
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $PgBin
    $psi.Arguments = '-D "' + $PgData + '" -p ' + $PgPort
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    [System.Diagnostics.Process]::Start($psi) | Out-Null
    Start-Sleep -Seconds 8
    if (Test-Port $PgPort) {
        Write-Host "      PostgreSQL 已就绪" -ForegroundColor Green
    } else {
        Write-Host "      PostgreSQL 启动失败，检查 $PgBin 是否存在" -ForegroundColor Red
    }
}

# ---------- 2. 后端 ----------
if (Test-Port $Port) {
    Write-Host "[2/3] 后端已在运行 (端口 $Port)" -ForegroundColor Green
} else {
    Write-Host "[2/3] 启动后端 ..." -ForegroundColor Yellow
    $pyArgs = @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1',
               '--port', "$Port", '--log-level', 'warning')
    Start-Process -FilePath $Py -ArgumentList $pyArgs -WorkingDirectory $Root -WindowStyle Hidden
    Write-Host '      等待服务就绪 ...' -ForegroundColor DarkGray
}

# ---------- 3. 等健康检查 ----------
Write-Host '[3/3] 等待服务就绪 ...' -ForegroundColor Yellow
if (Wait-Healthy 90) {
    Write-Host "      服务已就绪：$Url" -ForegroundColor Green
    Start-Sleep -Seconds 1
    Start-Process $Url
    Write-Host ''
    Write-Host '浏览器已打开。' -ForegroundColor Green
    Write-Host '（关窗口不会停后台服务，要停请点桌面上的「PM Agent 停止」）' -ForegroundColor Yellow
    Start-Sleep -Seconds 2
} else {
    Write-Host ''
    Write-Host "服务在 90 秒内没有响应，请检查：" -ForegroundColor Red
    Write-Host "  - 模型网关 http://127.0.0.1:18326 是否在运行" -ForegroundColor DarkGray
    Write-Host "  - 数据库端口 $PgPort 是否监听" -ForegroundColor DarkGray
    Write-Host "  - .env 里的 PM_LLM_MODEL 是否可用" -ForegroundColor DarkGray
    Write-Host ''
    Read-Host '按回车关闭'
}
