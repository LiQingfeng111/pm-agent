$ErrorActionPreference = 'Stop'
# 启动本地 PostgreSQL（本项目自带免安装版，端口 5433 避开 WSL 占用的 5432）
$pgRoot = if ($env:PM_PG_ROOT) { $env:PM_PG_ROOT } else { 'E:\pgsql' }
$pgData = if ($env:PM_PG_DATA) { $env:PM_PG_DATA } else { 'E:\pgdata' }
$port   = if ($env:PM_PG_PORT) { $env:PM_PG_PORT } else { '5433' }

$pgCtl = Join-Path $pgRoot 'bin\pg_ctl.exe'
if (-not (Test-Path $pgCtl)) { throw "找不到 $pgCtl，请先设置 PM_PG_ROOT" }

$listening = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
if ($listening) {
    Write-Host "[PG] 端口 $port 已在监听，跳过启动"
    exit 0
}

# 注意：不要用 Start-Process（中文路径 + NO_PROXY 大小写重复会报错），
# 也不要放在会被 kill 的 job 里，否则 postgres 子进程会被连带终止。
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = Join-Path $pgRoot 'bin\postgres.exe'
$psi.Arguments = "-D `"$pgData`" -p $port"
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$psi.RedirectStandardError = $true
$psi.RedirectStandardOutput = $true
$proc = [System.Diagnostics.Process]::Start($psi)
Write-Host "[PG] 已启动 pid=$($proc.Id) port=$port data=$pgData"

for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        Write-Host "[PG] 就绪"
        exit 0
    }
}
throw "[PG] 启动超时，请查看 $pgData\server.log"
