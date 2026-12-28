param(
    [ValidateSet('host', 'client')][string]$Mode = 'host',
    [int]$Enabled = 1
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$startup = [Environment]::GetFolderPath('Startup')
if (-not $startup) {
    $startup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'
}
$linkPath = Join-Path $startup '物流调度管理系统.lnk'
try {
    if ($Mode -eq 'host' -and $Enabled -eq 1) {
        $launch = Join-Path $root 'Launch.ps1'
        if (-not (Test-Path -LiteralPath $launch)) { exit 2 }
        $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $icon = Join-Path $root 'resources\icon.ico'
        if (-not (Test-Path -LiteralPath $icon)) { $icon = Join-Path $root '物流调度管理系统.exe' }
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($linkPath)
        $shortcut.TargetPath = $ps
        $shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $launch + '" -Background'
        $shortcut.WorkingDirectory = $root
        $shortcut.IconLocation = $icon + ',0'
        $shortcut.Description = '物流调度管理系统主机（登录后自动启动）'
        $shortcut.WindowStyle = 7
        $shortcut.Save()
    } elseif (Test-Path -LiteralPath $linkPath) {
        Remove-Item -LiteralPath $linkPath -Force -ErrorAction SilentlyContinue
    }
    exit 0
} catch {
    exit 3
}
