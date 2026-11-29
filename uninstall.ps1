<#
  CPU Load Keeper - Windows uninstaller.
      powershell -ExecutionPolicy Bypass -File "C:\Program Files\CpuLoadKeeper\uninstall.ps1" [-Purge]
  -Purge also deletes the reports and settings in C:\ProgramData\CpuLoadKeeper.
#>
param([switch]$Purge)
$ErrorActionPreference = 'Continue'
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    # copy ourselves out of the folder we are about to delete, then elevate
    $self = Join-Path $env:TEMP 'cpuloadkeeper-uninstall.ps1'
    Copy-Item $PSCommandPath $self -Force
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$self`"$(if ($Purge) { ' -Purge' })" -Wait
    return
}
$InstallDir = Join-Path $env:ProgramFiles 'CpuLoadKeeper'
$DataDir = Join-Path $env:ProgramData 'CpuLoadKeeper'
Write-Host '==> Stopping and removing the service' -ForegroundColor Cyan
if (Get-Service CpuLoadKeeper -ErrorAction SilentlyContinue) {
    Stop-Service CpuLoadKeeper -Force -ErrorAction SilentlyContinue
    & sc.exe delete CpuLoadKeeper | Out-Null
}
Get-CimInstance Win32_Process | Where-Object {
    ($_.ExecutablePath -and $_.ExecutablePath -like "$InstallDir\*") -or ($_.CommandLine -and $_.CommandLine -like '*-m cpuloadkeeper*')
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep 3
Write-Host '==> Removing the tray icon, Start-menu entry and command' -ForegroundColor Cyan
Remove-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -Name 'CpuLoadKeeperTray' -ErrorAction SilentlyContinue
Remove-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'CpuLoadKeeperTray', 'CpuLoadKeeper' -ErrorAction SilentlyContinue
Remove-Item (Join-Path $DataDir 'api.json') -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\CPU Load Keeper.lnk') -ErrorAction SilentlyContinue
$path = [Environment]::GetEnvironmentVariable('Path', 'Machine')
[Environment]::SetEnvironmentVariable('Path', (($path -split ';') | Where-Object { $_ -and $_ -ne $InstallDir }) -join ';', 'Machine')
Write-Host "==> Deleting $InstallDir" -ForegroundColor Cyan
Start-Sleep 1
Remove-Item -Recurse -Force $InstallDir -ErrorAction SilentlyContinue
if ($Purge) {
    Write-Host "==> Deleting reports and settings in $DataDir" -ForegroundColor Cyan
    # older installers could leave files with an empty permission list; make them deletable first
    & icacls $DataDir /setowner '*S-1-5-32-544' /T /C /Q 2>&1 | Out-Null
    & icacls $DataDir /reset /T /C /Q 2>&1 | Out-Null
    Remove-Item -Recurse -Force $DataDir -ErrorAction SilentlyContinue
}
else { Write-Host "Your reports and settings were kept in $DataDir (use -Purge to delete them)." }
Write-Host 'CPU Load Keeper was uninstalled.' -ForegroundColor Green
