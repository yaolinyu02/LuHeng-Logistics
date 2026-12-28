param([switch]$Background, [switch]$PassThru, [switch]$Compatibility)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$exe = Join-Path $root '物流调度管理系统.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [System.Windows.Forms.MessageBox]::Show('未找到物流调度管理系统主程序，请确认整个文件夹已完整解压。', '物流调度管理系统', 'OK', 'Error') | Out-Null
    } catch {}
    exit 1
}
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $exe
$psi.Arguments = ''
if ($Background) {
    $psi.Arguments = $psi.Arguments + ' --host-autostart'
}
$psi.WorkingDirectory = $root
$psi.UseShellExecute = $false
$psi.EnvironmentVariables.Remove('ELECTRON_RUN_AS_NODE') | Out-Null
$psi.EnvironmentVariables.Remove('ELECTRON_DISABLE_SANDBOX') | Out-Null
# 只有带 portable.flag 的便携版才把用户数据放在程序目录；安装版始终使用 %APPDATA%。
if (Test-Path -LiteralPath (Join-Path $root 'portable.flag')) {
    $data = Join-Path $root 'user-data'
    if (-not (Test-Path -LiteralPath $data)) {
        New-Item -ItemType Directory -Path $data -Force | Out-Null
    }
    $psi.EnvironmentVariables['LOGISTICS_USER_DATA_DIR'] = $data
}
if ($env:LOGISTICS_DEBUG_PORT) {
    $psi.Arguments = $psi.Arguments + ' --remote-debugging-port=' + $env:LOGISTICS_DEBUG_PORT
}
if ($Compatibility) { $psi.Arguments += ' --no-sandbox' }
$client = [System.Diagnostics.Process]::Start($psi)
if (!$Compatibility -and $client.WaitForExit(3500) -and $client.ExitCode -eq -2147483645) {
    Add-Type -AssemblyName System.Windows.Forms
    $choice = [System.Windows.Forms.MessageBox]::Show(
        "桌面程序启动失败 (0x80000003)。是否仅本次使用兼容模式？该模式关闭 Chromium 沙箱，请只连接可信主机。",
        "路衡启动诊断", 'YesNo', 'Warning', 'Button2')
    if ($choice -ne 'Yes') { exit 1 }
    $psi.Arguments += ' --no-sandbox'
    $client = [System.Diagnostics.Process]::Start($psi)
}
if ($PassThru) { $client }
