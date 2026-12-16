# PM Agent 一键停止
#
# 关掉窗口不会停服务（后端和数据库是独立进程），所以需要这个脚本。

$ErrorActionPreference = 'Continue'

$Port = 8765
$PgPort = 5433

Write-Host ''
Write-Host '==========================================' -ForegroundColor Cyan
Write-Host '   PM Agent  停止服务' -ForegroundColor Cyan
Write-Host '==========================================' -ForegroundColor Cyan
Write-Host ''

# ---------- 后端 ----------
$conn = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
if ($conn) {
    $procs = $conn | Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($procId in $procs) {
        $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
        if ($p) {
            Write-Host "停止后端 (PID $procId, $($p.ProcessName)) ..." -ForegroundColor Yellow
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Seconds 2
    if ([bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)) {
        Write-Host '后端停止失败' -ForegroundColor Red
    } else {
        Write-Host '后端已停止' -ForegroundColor Green
    }
} else {
    Write-Host "后端未在运行 (端口 $Port)" -ForegroundColor DarkGray
}

# ---------- PostgreSQL ----------
$pgConn = Get-NetTCPConnection -State Listen -LocalPort $PgPort -ErrorAction SilentlyContinue
if ($pgConn) {
    $pgProcs = Get-Process -Name postgres -ErrorAction SilentlyContinue
    if ($pgProcs) {
        Write-Host "停止 PostgreSQL ..." -ForegroundColor Yellow
        $pgProcs | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 3
    }
    if ([bool](Get-NetTCPConnection -State Listen -LocalPort $PgPort -ErrorAction SilentlyContinue)) {
        Write-Host 'PostgreSQL 停止失败' -ForegroundColor Red
    } else {
        Write-Host 'PostgreSQL 已停止' -ForegroundColor Green
    }
} else {
    Write-Host "PostgreSQL 未在运行 (端口 $PgPort)" -ForegroundColor DarkGray
}

Write-Host ''
Write-Host '服务已全部停止。' -ForegroundColor Green
Write-Host '（浏览器里的页面不会再更新，请一并关掉那个标签页）' -ForegroundColor Yellow
Start-Sleep -Seconds 2
