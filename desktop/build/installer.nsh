; Do not kill a running host or a separate portable client during upgrades.
!macro customCheckAppRunning
  checkDispatch:
    ${nsProcess::FindProcess} "${APP_EXECUTABLE_FILENAME}" $0
    StrCmp $0 603 dispatchStopped
    StrCmp $0 0 dispatchRunning
    MessageBox MB_OK|MB_ICONSTOP "无法确认调度系统是否已退出，请退出程序后重试。" /SD IDOK
    Abort
  dispatchRunning:
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "调度系统仍在运行。请先保存工作，通知客户端并从系统托盘退出主机，再点击重试。" /SD IDCANCEL IDRETRY checkDispatch
    Abort
  dispatchStopped:
!macroend

!macro customInstall
  IfFileExists "$newStartMenuLink" 0 +2
    CreateShortCut "$newStartMenuLink" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "$INSTDIR\Launch.ps1"' "$appExe" 0
  IfFileExists "$newDesktopLink" 0 +2
    CreateShortCut "$newDesktopLink" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "$INSTDIR\Launch.ps1"' "$appExe" 0
!macroend

!macro customUnInstall
  ; 移除本应用的开机启动快捷方式；卸载不删除业务数据，便于升级/重装恢复。
  Delete "$APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\物流调度管理系统.lnk"
!macroend
