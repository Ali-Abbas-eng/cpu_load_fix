<#
  CPU Load Keeper - Windows installer.

  One-line install (paste into PowerShell; Windows asks for administrator rights once):
      irm https://raw.githubusercontent.com/Ali-Abbas-eng/cpu_load_fix/main/install.ps1 | iex

  Or from a downloaded copy of the repository:
      powershell -ExecutionPolicy Bypass -File install.ps1

  What it does:
    1. removes any previous installation completely (your reports and settings are kept)
    2. installs a private Python runtime inside the app folder - it does not use or need any Python on
       the computer, so the background service can always run it
    3. checks the installation (imports + unit tests) BEFORE registering the service
    4. registers the "CpuLoadKeeper" Windows service (starts at boot, before sign-in) and allows
       signed-in users to start/stop it, so the tray and dashboard can start it themselves
    5. adds the tray icon at sign-in, a Start-menu entry and the `cpuloadkeeper` command
    6. waits until the service answers, then opens the dashboard
  A log of every run is written to C:\ProgramData\CpuLoadKeeper\install.log.
#>
param(
    [string]$Repo = $(if ($env:CLK_REPO) { $env:CLK_REPO } else { 'Ali-Abbas-eng/cpu_load_fix' }),
    [string]$Branch = $(if ($env:CLK_BRANCH) { $env:CLK_BRANCH } else { 'main' }),
    [string]$ClientUser = "$env:USERDOMAIN\$env:USERNAME",
    [string]$ClientSid = ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value),
    [switch]$NoTray,
    [switch]$NoLaunch,
    [string]$TestRoot      # developers: install into this folder without admin rights or service, then smoke-test
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$PyVersion = '3.12.10'
$ServiceName = 'CpuLoadKeeper'
if ($TestRoot) {
    $InstallDir = Join-Path $TestRoot 'app'; $DataDir = Join-Path $TestRoot 'data'
} else {
    $InstallDir = Join-Path $env:ProgramFiles 'CpuLoadKeeper'; $DataDir = Join-Path $env:ProgramData 'CpuLoadKeeper'
}
$Runtime = Join-Path $InstallDir 'runtime'
$RPy = Join-Path $Runtime 'python.exe'
$RPyw = Join-Path $Runtime 'pythonw.exe'
function Step($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Note($m) { Write-Host "    $m" -ForegroundColor DarkGray }
# Run a native program and capture stdout+stderr as text. (Windows PowerShell turns native stderr into
# terminating errors when $ErrorActionPreference is 'Stop' - this keeps warnings from aborting the install.)
function Invoke-Native([string]$Exe, [string[]]$ArgList) {
    $ErrorActionPreference = 'Continue'
    $out = & $Exe @ArgList 2>&1 | ForEach-Object { "$_" }
    $script:NativeExit = $LASTEXITCODE
    return $out
}

# ------------------------------------------------------------------ administrator rights
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin -and -not $TestRoot) {
    Step 'Administrator rights are needed to install the background service - asking Windows...'
    $self = $PSCommandPath
    if (-not $self) {
        $self = Join-Path $env:TEMP 'cpuloadkeeper-install.ps1'
        Invoke-WebRequest "https://raw.githubusercontent.com/$Repo/$Branch/install.ps1" -OutFile $self -UseBasicParsing
    }
    $argList = "-NoProfile -ExecutionPolicy Bypass -File `"$self`" -Repo `"$Repo`" -Branch `"$Branch`" -ClientUser `"$ClientUser`" -ClientSid `"$ClientSid`""
    if ($NoTray) { $argList += ' -NoTray' }
    if ($NoLaunch) { $argList += ' -NoLaunch' }
    try { $p = Start-Process powershell.exe -Verb RunAs -ArgumentList $argList -Wait -PassThru }
    catch { Write-Host 'Installation cancelled (administrator rights were not granted).' -ForegroundColor Yellow; return }
    if ($p.ExitCode -ne 0) { Write-Host "Installation failed - see $DataDir\install.log" -ForegroundColor Red }
    else { Write-Host 'CPU Load Keeper is installed and running.' -ForegroundColor Green }
    return
}

New-Item -ItemType Directory -Force $DataDir | Out-Null

# Data-folder permissions. Set them on the FOLDER only - files inherit them. (Installers up to dff0ad2 ran
# icacls with /T, which left every file that already existed with an EMPTY permission list - even
# administrators were denied - so re-installing failed. This repairs such folders first.)
function Set-DataFolderAccess {
    if (-not $isAdmin) { return }
    $null = Invoke-Native icacls @($DataDir, '/setowner', '*S-1-5-32-544', '/T', '/C', '/Q')   # admins own everything again
    $null = Invoke-Native icacls @($DataDir, '/reset', '/T', '/C', '/Q')                      # every file inherits from the folder
    $out = Invoke-Native icacls @($DataDir, '/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F',
                                  "*${ClientSid}:(OI)(CI)RX", '*S-1-5-4:(OI)(CI)RX', '/C', '/Q')
    if ($NativeExit) { $out | ForEach-Object { Note $_ } }
    $secret = Join-Path $DataDir 'ai\secret.bin'       # the AI key stays readable by SYSTEM/admins only
    if (Test-Path $secret) { $null = Invoke-Native icacls @($secret, '/inheritance:r', '/grant:r', '*S-1-5-18:F', '*S-1-5-32-544:F', '/C', '/Q') }
}
Set-DataFolderAccess
try { Start-Transcript -Path (Join-Path $DataDir 'install.log') -Force | Out-Null } catch { }
$failed = $false
try {
Write-Host "CPU Load Keeper installer  (user: $ClientUser, $([Environment]::OSVersion.VersionString), $env:PROCESSOR_ARCHITECTURE)"

# ------------------------------------------------------------------ 1. get the code (no git needed)
$here = if ($PSCommandPath) { Split-Path -Parent $PSCommandPath } else { $null }
if ($here -and (Test-Path (Join-Path $here 'cpuloadkeeper\__main__.py'))) {
    $Source = $here
    Step "Installing from $Source"
} else {
    Step "Downloading CPU Load Keeper ($Repo, branch $Branch)"
    $tmp = Join-Path $env:TEMP ('clk-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory $tmp | Out-Null
    Invoke-WebRequest "https://github.com/$Repo/archive/refs/heads/$Branch.zip" -OutFile "$tmp\src.zip" -UseBasicParsing
    Expand-Archive "$tmp\src.zip" -DestinationPath $tmp
    $Source = (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName
}
if ((Resolve-Path $Source).Path.TrimEnd('\') -eq $InstallDir.TrimEnd('\')) {
    throw "Run the installer from the repository or the one-line command, not from $InstallDir."
}

# ------------------------------------------------------------------ 2. remove the previous installation
function Remove-PreviousInstallation {
    Step 'Removing any previous installation (your reports and settings are kept)'
    if (Get-Service $ServiceName -ErrorAction SilentlyContinue) {
        Note 'stopping and deleting the old service'
        $null = Invoke-Native sc.exe @('stop', $ServiceName)
        for ($i = 0; $i -lt 20 -and (Get-Service $ServiceName).Status -ne 'Stopped'; $i++) { Start-Sleep -Milliseconds 500 }
        $null = Invoke-Native sc.exe @('delete', $ServiceName)
        for ($i = 0; $i -lt 30 -and (Get-Service $ServiceName -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Milliseconds 500 }
        if (Get-Service $ServiceName -ErrorAction SilentlyContinue) {
            throw 'The old service is still marked for deletion (close the Services window / Task Manager and run the installer again).'
        }
    }
    # every process of the old installation: its own executables, and old venv launchers that ran a system Python
    Get-CimInstance Win32_Process | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath -like "$InstallDir\*") -or ($_.CommandLine -and $_.CommandLine -like '*-m cpuloadkeeper*')
    } | ForEach-Object { Note "stopping $($_.Name) ($($_.ProcessId))"; Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 3     # load workers exit on their own within 2 s of their parent
    Remove-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -Name 'CpuLoadKeeperTray' -ErrorAction SilentlyContinue
    Remove-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'CpuLoadKeeperTray', 'CpuLoadKeeper' -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\CPU Load Keeper.lnk') -ErrorAction SilentlyContinue
    $path = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $clean = (($path -split ';') | Where-Object { $_ -and $_.TrimEnd('\') -ne $InstallDir }) -join ';'
    if ($clean -ne $path) { [Environment]::SetEnvironmentVariable('Path', $clean, 'Machine') }
    Remove-Item (Join-Path $DataDir 'api.json') -Force -ErrorAction SilentlyContinue
    if (Test-Path $InstallDir) {
        Note "deleting $InstallDir"
        for ($i = 0; $i -lt 6 -and (Test-Path $InstallDir); $i++) {
            Remove-Item -Recurse -Force $InstallDir -ErrorAction SilentlyContinue
            if (Test-Path $InstallDir) { Start-Sleep 2 }
        }
        if (Test-Path $InstallDir) { throw "Could not delete $InstallDir (a file is in use). Restart the computer and run the installer again." }
    }
}
if (-not $TestRoot) { Remove-PreviousInstallation }
elseif (Test-Path $InstallDir) { Remove-Item -Recurse -Force $InstallDir }

# ------------------------------------------------------------------ 3. copy the app
Step "Copying files to $InstallDir"
New-Item -ItemType Directory -Force $InstallDir | Out-Null
$null = Invoke-Native robocopy @($Source, $InstallDir, '/MIR', '/XD', '.venv', '.git', '__pycache__', 'runtime', 'data', '/XF', '*.pyc', '/NFL', '/NDL', '/NJH', '/NJS', '/NP')
if ($NativeExit -ge 8) { throw "Copying files failed (robocopy $NativeExit)" }

# ------------------------------------------------------------------ 4. private Python runtime
Step "Installing the private Python $PyVersion runtime"
$arch = switch ($env:PROCESSOR_ARCHITECTURE) { 'ARM64' { 'arm64' } 'x86' { 'win32' } default { 'amd64' } }
$dl = Join-Path $env:TEMP ('clk-py-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory $dl | Out-Null
Invoke-WebRequest "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-$arch.zip" -OutFile "$dl\py.zip" -UseBasicParsing
Expand-Archive "$dl\py.zip" -DestinationPath $Runtime -Force
$pth = Get-ChildItem $Runtime -Filter 'python3*._pth' | Select-Object -First 1
$zipName = (Get-ChildItem $Runtime -Filter 'python3*.zip' | Select-Object -First 1).Name
# search path: the stdlib zip, the runtime, the app folder (..) and site-packages
[IO.File]::WriteAllText($pth.FullName, "$zipName`r`n.`r`n..`r`nLib\site-packages`r`nimport site`r`n")
Invoke-WebRequest 'https://bootstrap.pypa.io/get-pip.py' -OutFile "$dl\get-pip.py" -UseBasicParsing
$out = Invoke-Native $RPy @("$dl\get-pip.py", '--no-warn-script-location', '-q')
if ($NativeExit) { $out | Select-Object -Last 10 | ForEach-Object { Note $_ }; throw 'Installing pip into the private runtime failed (is the internet connection working?)' }
Step 'Installing the Python packages (this can take a minute)'
$pipArgs = @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-warn-script-location', '-q')
$out = Invoke-Native $RPy ($pipArgs + @('-r', (Join-Path $InstallDir 'requirements.txt')))
if ($NativeExit) { $out | Select-Object -Last 15 | ForEach-Object { Note $_ }; throw 'Installing Python packages failed (is the internet connection working?)' }
$out = Invoke-Native $RPy ($pipArgs + @('pywebview'))
if ($NativeExit) { Note 'native window support (pywebview) unavailable - the dashboard opens in a browser window instead' }
Remove-Item -Recurse -Force $dl -ErrorAction SilentlyContinue

# ------------------------------------------------------------------ 5. check the installation before using it
Step 'Checking the installation'
$check = Invoke-Native $RPy @('-c', "import cpuloadkeeper.service, cpuloadkeeper.tray, psutil; print('import-ok')")
if (($check -join ' ') -notmatch 'import-ok') { throw "The app cannot be loaded: $($check -join ' ')" }
$testData = Join-Path $env:TEMP ('clk-selftest-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$env:CPULOADKEEPER_DATA = $testData
$tests = Invoke-Native $RPy @('-c', "import sys, runpy; sys.path.insert(0, r'$InstallDir'); sys.argv = ['unittest', 'discover', '-s', r'$InstallDir\tests', '-t', r'$InstallDir']; runpy.run_module('unittest', run_name='__main__')")
$testsOk = ($NativeExit -eq 0)
Remove-Item Env:\CPULOADKEEPER_DATA
Remove-Item -Recurse -Force $testData -ErrorAction SilentlyContinue
if (-not $testsOk) { $tests | Select-Object -Last 25 | ForEach-Object { Note $_ }; throw 'The self-test failed (details above).' }
Note (($tests | Where-Object { $_ -match '^Ran ' }) -join ' ')
$null = Invoke-Native $RPy @('-c', "from cpuloadkeeper.tray import make_icon; make_icon('', (0,95,184), 0, 256).save(r'$InstallDir\cpuloadkeeper.ico', sizes=[(16,16),(32,32),(48,48),(256,256)])")

# ------------------------------------------------------------------ 6. build the service host
Step 'Building the Windows service'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
$SvcExe = Join-Path $InstallDir 'service\windows\CpuLoadKeeperService.exe'
$cscOut = Invoke-Native $csc @('/nologo', '/target:exe', '/optimize+', "/out:$SvcExe", '/r:System.ServiceProcess.dll', (Join-Path $InstallDir 'service\windows\CpuLoadKeeperService.cs'))
if ($NativeExit) { throw "Building the service host failed: $($cscOut -join ' ')" }

if ($TestRoot) {
    # -------------------------------------------------------------- developer smoke test (no service, no admin)
    Step 'Smoke test: running the engine from the private runtime as the current user'
    $env:CPULOADKEEPER_DATA = $DataDir
    $eng = Start-Process $RPy -ArgumentList '-m', 'cpuloadkeeper', 'service' -WorkingDirectory $env:TEMP -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput "$TestRoot\engine.out" -RedirectStandardError "$TestRoot\engine.err"
    $up = $false
    for ($i = 0; $i -lt 40 -and -not $up; $i++) { Start-Sleep -Milliseconds 750; $null = Invoke-Native $RPy @('-m', 'cpuloadkeeper', 'status'); $up = ($NativeExit -eq 0) }
    if ($up) { Invoke-Native $RPy @('-m', 'cpuloadkeeper', 'status') | Select-String '"level_name"|"mode"|"cpu":' | ForEach-Object { Note $_.Line.Trim() } }
    $null = Invoke-Native $RPy @('-m', 'cpuloadkeeper', 'stop')
    if (-not $eng.WaitForExit(15000)) { $null = Invoke-Native taskkill @('/T', '/F', '/PID', "$($eng.Id)") }
    Remove-Item Env:\CPULOADKEEPER_DATA
    if (-not $up) { Get-Content "$TestRoot\engine.err" -Tail 20 | ForEach-Object { Note $_ }; throw 'Smoke test: the engine did not answer.' }
    Write-Host 'Smoke test passed.' -ForegroundColor Green
    return
}

# ------------------------------------------------------------------ 7. data folder and permissions
Step "Preparing the data folder $DataDir"
$install = @{ client_user = $ClientUser; client_sid = $ClientSid; installed = (Get-Date).ToString('o'); install_dir = $InstallDir } | ConvertTo-Json
$installJson = Join-Path $DataDir 'install.json'
Remove-Item $installJson -Force -ErrorAction SilentlyContinue
# permissions come from the folder (set by Set-DataFolderAccess): SYSTEM + Administrators full,
# the installing account and signed-in users read-only
[IO.File]::WriteAllText($installJson, $install, (New-Object Text.UTF8Encoding $false))
# verify the service account will be able to write here (it runs as SYSTEM; admins have the same rights)
$probe = Join-Path $DataDir 'events.jsonl'
if (Test-Path $probe) {
    try { $fs = [IO.File]::Open($probe, 'Append', 'Write', 'ReadWrite'); $fs.Close() }
    catch { throw "The data folder is still not writable ($($_.Exception.Message)). Restart the computer and run the installer again." }
}

# ------------------------------------------------------------------ 8. register and start the service
Step 'Registering the CpuLoadKeeper service (starts at every boot)'
$binPath = "`"$SvcExe`" `"$RPy`" `"$InstallDir`""
New-Service -Name $ServiceName -BinaryPathName $binPath -DisplayName 'CPU Load Keeper' -StartupType Automatic `
    -Description 'Keeps a small CPU load running so laptops that freeze on idle stay responsive; detects and reports freezes.' | Out-Null
$null = Invoke-Native sc.exe @('failure', $ServiceName, 'reset=', '86400', 'actions=', 'restart/5000/restart/15000/restart/60000')
# let signed-in (interactive) users start and stop the service, so the tray/dashboard can start it themselves
$sd = ((Invoke-Native sc.exe @('sdshow', $ServiceName)) | Where-Object { $_ -match '^D:' } | Select-Object -First 1)
if ($sd -and $sd -notmatch '\(A;;RPWPLCRC;;;IU\)') {
    $i = $sd.IndexOf('S:')
    $newSd = if ($i -ge 0) { $sd.Substring(0, $i) + '(A;;RPWPLCRC;;;IU)' + $sd.Substring($i) } else { $sd + '(A;;RPWPLCRC;;;IU)' }
    $out = Invoke-Native sc.exe @('sdset', $ServiceName, $newSd)
    if ($NativeExit) { Note "could not let signed-in users start the service: $($out -join ' ')" }
}
Start-Service $ServiceName

# ------------------------------------------------------------------ 9. tray, Start menu, command
Step 'Adding the tray icon, Start-menu entry and the cpuloadkeeper command'
if (-not $NoTray) { Set-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -Name 'CpuLoadKeeperTray' -Value "`"$RPyw`" -m cpuloadkeeper tray" }
$shell = New-Object -ComObject WScript.Shell
$menu = Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\CPU Load Keeper.lnk'
foreach ($l in @(@($menu, 'dashboard'), @((Join-Path $InstallDir 'Tray.lnk'), 'tray'), @((Join-Path $InstallDir 'Dashboard.lnk'), 'dashboard'))) {
    $s = $shell.CreateShortcut($l[0]); $s.TargetPath = $RPyw; $s.Arguments = "-m cpuloadkeeper $($l[1])"
    $s.WorkingDirectory = $InstallDir; $s.Description = 'CPU Load Keeper'
    if (Test-Path "$InstallDir\cpuloadkeeper.ico") { $s.IconLocation = "$InstallDir\cpuloadkeeper.ico" }
    $s.Save()
}
Set-Content (Join-Path $InstallDir 'cpuloadkeeper.cmd') "@`"$RPy`" -m cpuloadkeeper %*" -Encoding ASCII
$path = [Environment]::GetEnvironmentVariable('Path', 'Machine')
if (($path -split ';') -notcontains $InstallDir) { [Environment]::SetEnvironmentVariable('Path', "$path;$InstallDir", 'Machine') }

# ------------------------------------------------------------------ 10. verify the service really works
Step 'Waiting for the service to answer'
$ok = $false
for ($i = 0; $i -lt 80 -and -not $ok; $i++) {
    Start-Sleep -Milliseconds 750
    try {
        $api = Get-Content (Join-Path $DataDir 'api.json') -Raw | ConvertFrom-Json
        $r = Invoke-WebRequest "http://127.0.0.1:$($api.port)/api/status?samples=0" -Headers @{ 'X-Auth-Token' = $api.token } -UseBasicParsing -TimeoutSec 3
        $ok = $r.StatusCode -eq 200
    } catch { }
}
if (-not $ok) {
    Write-Host 'The service did not answer. Details:' -ForegroundColor Red
    Note "service status: $((Get-Service $ServiceName).Status)"
    Get-Content (Join-Path $DataDir 'service.log') -Tail 30 -ErrorAction SilentlyContinue | ForEach-Object { Note $_ }
    throw 'The service did not start correctly (see the details above).'
}
$st = (Invoke-WebRequest "http://127.0.0.1:$($api.port)/api/status?samples=0" -Headers @{ 'X-Auth-Token' = $api.token } -UseBasicParsing).Content | ConvertFrom-Json
Note "service is running: keeping $($st.level_name), $($st.mode) mode"

if (-not $NoLaunch) {
    # start through Explorer so the tray and window run as the signed-in user, not as administrator
    if (-not $NoTray) { Start-Process explorer.exe (Join-Path $InstallDir 'Tray.lnk') }
    Start-Process explorer.exe (Join-Path $InstallDir 'Dashboard.lnk')
}
Write-Host ''
Write-Host 'CPU Load Keeper is installed and running.' -ForegroundColor Green
Write-Host '  * Protection starts automatically at every boot (Windows service "CpuLoadKeeper").'
Write-Host '  * Open the dashboard from the tray icon, the Start menu, or with:  cpuloadkeeper dashboard'
Write-Host '  * Uninstall:  powershell -ExecutionPolicy Bypass -File "C:\Program Files\CpuLoadKeeper\uninstall.ps1"'
} catch {
    $failed = $true
    Write-Host ''
    Write-Host "Installation failed: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "A full log is in $DataDir\install.log" -ForegroundColor Red
} finally {
    try { Stop-Transcript | Out-Null } catch { }
}
if ($failed) {
    if ($PSCommandPath -and -not $TestRoot) { Read-Host 'Press Enter to close' | Out-Null; exit 1 }   # elevated window: keep the message visible
    if ($TestRoot) { exit 1 }
    return                                                                                            # irm | iex: never close the user's window
}
if ($PSCommandPath -and -not $TestRoot -and -not $NoLaunch) { Start-Sleep 3 }
