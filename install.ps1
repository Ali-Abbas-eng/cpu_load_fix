<#
  CPU Load Keeper - Windows installer.

  One-line install (paste into PowerShell; you will be asked for administrator rights):
      irm https://raw.githubusercontent.com/Ali-Abbas-eng/cpu_load_fix/main/install.ps1 | iex

  Or from a downloaded copy of the repository:
      powershell -ExecutionPolicy Bypass -File install.ps1

  What it does: installs Python if needed, copies the app to "C:\Program Files\CpuLoadKeeper",
  creates a private Python environment, registers the "CpuLoadKeeper" Windows service (starts at
  boot, before sign-in), adds the tray icon at sign-in, a Start-menu entry and the `cpuloadkeeper`
  command, then opens the dashboard. Running it again upgrades in place and keeps your data.
#>
param(
    [string]$Repo = $(if ($env:CLK_REPO) { $env:CLK_REPO } else { 'Ali-Abbas-eng/cpu_load_fix' }),
    [string]$Branch = $(if ($env:CLK_BRANCH) { $env:CLK_BRANCH } else { 'main' }),
    [string]$ClientUser = "$env:USERDOMAIN\$env:USERNAME",
    [switch]$NoTray,
    [switch]$NoLaunch
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$InstallDir = Join-Path $env:ProgramFiles 'CpuLoadKeeper'
$DataDir = Join-Path $env:ProgramData 'CpuLoadKeeper'
$ServiceName = 'CpuLoadKeeper'
function Step($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Note($m) { Write-Host "    $m" -ForegroundColor DarkGray }

# ------------------------------------------------------------------ 1. administrator rights
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Step 'Administrator rights are needed to install the background service - asking Windows...'
    $self = $PSCommandPath
    if (-not $self) {
        $self = Join-Path $env:TEMP 'cpuloadkeeper-install.ps1'
        Invoke-WebRequest "https://raw.githubusercontent.com/$Repo/$Branch/install.ps1" -OutFile $self -UseBasicParsing
    }
    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$self`" -Repo `"$Repo`" -Branch `"$Branch`" -ClientUser `"$ClientUser`""
    if ($NoTray) { $argList += ' -NoTray' }
    if ($NoLaunch) { $argList += ' -NoLaunch' }
    $p = Start-Process powershell.exe -Verb RunAs -ArgumentList $argList -Wait -PassThru
    if ($p.ExitCode -ne 0) { Write-Host "Installation failed (exit code $($p.ExitCode))." -ForegroundColor Red }
    return
}

try {
# ------------------------------------------------------------------ 2. get the code (no git needed)
$here = if ($PSCommandPath) { Split-Path -Parent $PSCommandPath } else { $null }
if ($here -and (Test-Path (Join-Path $here 'cpuloadkeeper\__main__.py'))) {
    $Source = $here
    Step "Installing from $Source"
} else {
    Step "Downloading CPU Load Keeper ($Repo, branch $Branch)"
    $tmp = Join-Path $env:TEMP ('clk-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory $tmp | Out-Null
    $zip = Join-Path $tmp 'src.zip'
    Invoke-WebRequest "https://github.com/$Repo/archive/refs/heads/$Branch.zip" -OutFile $zip -UseBasicParsing
    Expand-Archive $zip -DestinationPath $tmp
    $Source = (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName
}

# ------------------------------------------------------------------ 3. Python 3.10+
function Find-Python {
    $candidates = @(
        @('py', '-3.13'), @('py', '-3.12'), @('py', '-3.11'), @('py', '-3.10'), @('python', $null),
        @("$env:ProgramFiles\Python313\python.exe", $null), @("$env:ProgramFiles\Python312\python.exe", $null),
        @("$env:ProgramFiles\Python311\python.exe", $null))
    foreach ($c in $candidates) {
        try {
            $a = @(); if ($c[1]) { $a += $c[1] }
            $a += @('-c', 'import sys;print(sys.version_info>=(3,10));print(sys.executable)')
            $out = & $c[0] @a 2>$null
            if ($out -and $out[0] -eq 'True' -and (Test-Path $out[1])) { return $out[1] }
        } catch { }
    }
    return $null
}
Step 'Looking for Python 3.10 or newer'
$Py = Find-Python
if (-not $Py) {
    Step 'Installing Python 3.12 (for all users)'
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        & winget install --id Python.Python.3.12 -e --scope machine --silent --accept-package-agreements --accept-source-agreements | Out-Null
    }
    $Py = Find-Python
    if (-not $Py) {
        $pyExe = Join-Path $env:TEMP 'python-3.12-installer.exe'
        Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile $pyExe -UseBasicParsing
        Start-Process $pyExe -ArgumentList '/quiet InstallAllUsers=1 PrependPath=1 Include_test=0' -Wait
        $Py = Find-Python
    }
    if (-not $Py) { throw 'Python could not be installed automatically. Install Python 3.12 from https://www.python.org and run this installer again.' }
}
Note "Using $Py"
if ($Py -like "$env:USERPROFILE*") { Note 'Python is installed for your user only; the service will use it from there.' }

# ------------------------------------------------------------------ 4. stop a running copy
$svc = Get-Service $ServiceName -ErrorAction SilentlyContinue
if ($svc -and $svc.Status -ne 'Stopped') { Step 'Stopping the running service'; Stop-Service $ServiceName -Force -ErrorAction SilentlyContinue }
Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath -like "$InstallDir\*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

# ------------------------------------------------------------------ 5. copy the app
Step "Copying files to $InstallDir"
New-Item -ItemType Directory -Force $InstallDir | Out-Null
if ((Resolve-Path $Source).Path -ne (Resolve-Path $InstallDir).Path) {
    & robocopy $Source $InstallDir /MIR /XD .venv .git __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying files failed (robocopy $LASTEXITCODE)" }
}

# ------------------------------------------------------------------ 6. private Python environment
Step 'Setting up the Python environment (this can take a minute)'
$Venv = Join-Path $InstallDir '.venv'
$VPy = Join-Path $Venv 'Scripts\python.exe'
$VPyw = Join-Path $Venv 'Scripts\pythonw.exe'
if (-not (Test-Path $VPy)) { & $Py -m venv $Venv; if ($LASTEXITCODE) { throw 'Could not create the Python environment' } }
& $VPy -m pip install --disable-pip-version-check -q --upgrade pip 2>$null | Out-Null
& $VPy -m pip install --disable-pip-version-check -q -r (Join-Path $InstallDir 'requirements.txt')
if ($LASTEXITCODE) { throw 'Installing Python packages failed (is the internet connection working?)' }
& $VPy -m pip install --disable-pip-version-check -q pywebview 2>$null | Out-Null
if ($LASTEXITCODE) { Note 'Native window support (pywebview) unavailable - the dashboard opens in your browser instead.' }
$site = & $VPy -c "import sysconfig;print(sysconfig.get_paths()['purelib'])"
Set-Content -Path (Join-Path $site 'cpuloadkeeper.pth') -Value $InstallDir -Encoding ASCII
& $VPy -c "from cpuloadkeeper.tray import make_icon; make_icon('', (0,95,184), 0, 256).save(r'$InstallDir\cpuloadkeeper.ico', sizes=[(16,16),(32,32),(48,48),(256,256)])" 2>$null

# ------------------------------------------------------------------ 7. build the service host
Step 'Building the Windows service'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
$SvcExe = Join-Path $InstallDir 'service\windows\CpuLoadKeeperService.exe'
& $csc /nologo /target:exe /optimize+ "/out:$SvcExe" /r:System.ServiceProcess.dll (Join-Path $InstallDir 'service\windows\CpuLoadKeeperService.cs')
if ($LASTEXITCODE) { throw 'Building the service host failed' }

# ------------------------------------------------------------------ 8. data folder, permissions
Step "Preparing the data folder $DataDir"
New-Item -ItemType Directory -Force $DataDir | Out-Null
$install = @{ client_user = $ClientUser; installed = (Get-Date).ToString('o'); install_dir = $InstallDir } | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $DataDir 'install.json'), $install, (New-Object Text.UTF8Encoding $false))
& icacls $DataDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' "${ClientUser}:(OI)(CI)RX" /T /C /Q | Out-Null

# ------------------------------------------------------------------ 9. register and start the service
Step 'Registering the CpuLoadKeeper service (starts at every boot)'
$binPath = "`"$SvcExe`" `"$VPy`" `"$InstallDir`""
if (Get-Service $ServiceName -ErrorAction SilentlyContinue) {
    & sc.exe config $ServiceName binPath= $binPath start= auto | Out-Null
} else {
    New-Service -Name $ServiceName -BinaryPathName $binPath -DisplayName 'CPU Load Keeper' -StartupType Automatic `
        -Description 'Keeps a small CPU load running so laptops that freeze on idle stay responsive; detects and reports freezes.' | Out-Null
}
& sc.exe failure $ServiceName reset= 86400 actions= restart/5000/restart/15000/restart/60000 | Out-Null
Start-Service $ServiceName

# ------------------------------------------------------------------ 10. tray, Start menu, command
Step 'Adding the tray icon, Start-menu entry and the cpuloadkeeper command'
$runKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'
if ($NoTray) { Remove-ItemProperty $runKey -Name 'CpuLoadKeeperTray' -ErrorAction SilentlyContinue }
else { Set-ItemProperty $runKey -Name 'CpuLoadKeeperTray' -Value "`"$VPyw`" -m cpuloadkeeper tray" }
$shell = New-Object -ComObject WScript.Shell
$menu = Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\CPU Load Keeper.lnk'
foreach ($l in @(@($menu, 'dashboard'), @((Join-Path $InstallDir 'Tray.lnk'), 'tray'), @((Join-Path $InstallDir 'Dashboard.lnk'), 'dashboard'))) {
    $s = $shell.CreateShortcut($l[0]); $s.TargetPath = $VPyw; $s.Arguments = "-m cpuloadkeeper $($l[1])"
    $s.WorkingDirectory = $InstallDir; $s.Description = 'CPU Load Keeper'
    if (Test-Path "$InstallDir\cpuloadkeeper.ico") { $s.IconLocation = "$InstallDir\cpuloadkeeper.ico" }
    $s.Save()
}
Set-Content (Join-Path $InstallDir 'cpuloadkeeper.cmd') "@`"$VPy`" -m cpuloadkeeper %*" -Encoding ASCII
$path = [Environment]::GetEnvironmentVariable('Path', 'Machine')
if (($path -split ';') -notcontains $InstallDir) { [Environment]::SetEnvironmentVariable('Path', "$path;$InstallDir", 'Machine') }

# ------------------------------------------------------------------ 11. wait for the service, open the UI
Step 'Waiting for the service to come up'
$ok = $false
for ($i = 0; $i -lt 40 -and -not $ok; $i++) {
    Start-Sleep -Milliseconds 750
    try {
        $api = Get-Content (Join-Path $DataDir 'api.json') -Raw | ConvertFrom-Json
        $r = Invoke-WebRequest "http://127.0.0.1:$($api.port)/api/status?samples=0" -Headers @{ 'X-Auth-Token' = $api.token } -UseBasicParsing -TimeoutSec 3
        $ok = $r.StatusCode -eq 200
    } catch { }
}
if (-not $ok) { Note "The service did not answer yet - see $DataDir\service.log" }
if (-not $NoLaunch) {
    # start through Explorer so the tray and window run as you, not as administrator
    if (-not $NoTray) { Start-Process explorer.exe (Join-Path $InstallDir 'Tray.lnk') }
    Start-Process explorer.exe (Join-Path $InstallDir 'Dashboard.lnk')
}
Write-Host ''
Write-Host 'CPU Load Keeper is installed and running.' -ForegroundColor Green
Write-Host '  * Protection starts automatically at every boot (Windows service "CpuLoadKeeper").'
Write-Host '  * Open the dashboard from the tray icon, the Start menu, or with:  cpuloadkeeper dashboard'
Write-Host '  * Uninstall:  powershell -ExecutionPolicy Bypass -File "C:\Program Files\CpuLoadKeeper\uninstall.ps1"'
} catch {
    Write-Host ''
    Write-Host "Installation failed: $($_.Exception.Message)" -ForegroundColor Red
    if ($PSCommandPath) { Read-Host 'Press Enter to close' | Out-Null; exit 1 }   # elevated window: keep the message visible
    return                                                                          # irm | iex: never close the user's window
}
if ($PSCommandPath -and $Host.Name -eq 'ConsoleHost' -and -not $NoLaunch) { Start-Sleep 4 }
