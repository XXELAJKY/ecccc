# Spolocne funkcie instalatora. Kompatibilne s Windows PowerShell 5.1 aj PowerShell 7.
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$script:LogFile = Join-Path $env:TEMP 'routermon-install.log'
$script:TaskName = 'RouterMonitor'
$script:FwRule = 'Router Monitor (HTTPS)'

function Write-Log([string]$Msg, [string]$Level = 'INFO') {
    $line = '{0} [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Msg
    Add-Content -Path $script:LogFile -Value $line -Encoding UTF8
    $color = switch ($Level) { 'ERROR' { 'Red' } 'WARN' { 'Yellow' } 'OK' { 'Green' } default { 'Gray' } }
    Write-Host $line -ForegroundColor $color
}

function Assert-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Spustite skript ako spravca (install.cmd si prava vyziada sam).'
    }
}

function Test-PortFree([int]$Port) {
    $l = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    return -not $l
}

function Get-PortOwner([int]$Port) {
    $l = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($l) { $p = Get-Process -Id $l.OwningProcess -ErrorAction SilentlyContinue; if ($p) { return "$($p.ProcessName) (PID $($p.Id))" } }
    return 'nezname'
}

function Invoke-Quiet([string]$Exe, [string[]]$Arguments) {
    # Spusti natívny príkaz, ignoruje stderr aj chybový kód (Windows PowerShell 5.1 pri $ErrorActionPreference='Stop'
    # inak ukončí skript už pri samotnom texte na stderr, napr. "No suitable Python runtime found").
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & $Exe @Arguments 2>$null; return @{ Code = $LASTEXITCODE; Out = (($out | Out-String).Trim()) } }
    catch { return @{ Code = 1; Out = '' } }
    finally { $ErrorActionPreference = $prev }
}

function Test-PythonExe([string]$Exe, [string[]]$Prefix = @()) {
    # Vrati cestu k python.exe, ak ide o Python >= 3.11, inak $null.
    # Pozor: vo Windows PowerShell 5.1 sa vnutorne uvodzovky v argumentoch strácajú, preto ich v kode pre Python nepouzivame.
    $r = Invoke-Quiet $Exe ($Prefix + @('-c', 'import sys;print(sys.executable);sys.exit(0 if sys.version_info>=(3,11) else 1)'))
    $path = ($r.Out -split "`r?`n" | Select-Object -First 1)
    if ($r.Code -eq 0 -and $path -and (Test-Path $path) -and ($path -notlike '*WindowsApps*')) { return $path }
    return $null
}

function Find-Python {
    # Hlada Python >= 3.11 (py launcher, PATH, standardne umiestnenia).
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        foreach ($v in '-3.13', '-3.12', '-3.11') {
            $p = Test-PythonExe $py.Source @($v); if ($p) { return $p }
        }
        $p = Test-PythonExe $py.Source @('-3'); if ($p) { return $p }
    }
    # Register: Python z python.org (aj pre jedneho pouzivatela) sa tam zapisuje s cestou k python.exe
    foreach ($root in 'HKLM:\SOFTWARE\Python\PythonCore', 'HKLM:\SOFTWARE\WOW6432Node\Python\PythonCore', 'HKCU:\SOFTWARE\Python\PythonCore') {
        if (-not (Test-Path $root)) { continue }
        foreach ($ver in (Get-ChildItem $root -ErrorAction SilentlyContinue | Sort-Object Name -Descending)) {
            $ip = Get-ItemProperty (Join-Path $ver.PSPath 'InstallPath') -ErrorAction SilentlyContinue
            if (-not $ip) { continue }
            $exe = $ip.ExecutablePath
            if (-not $exe -and $ip.'(default)') { $exe = Join-Path $ip.'(default)' 'python.exe' }
            if ($exe -and (Test-Path $exe)) { $p = Test-PythonExe $exe; if ($p) { return $p } }
        }
    }
    $c = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($c -and $c.Source -notlike '*WindowsApps*') { $p = Test-PythonExe $c.Source; if ($p) { return $p } }
    foreach ($d in 'C:\Program Files\Python313', 'C:\Program Files\Python312', 'C:\Program Files\Python311', "$env:LOCALAPPDATA\Programs\Python\Python313", "$env:LOCALAPPDATA\Programs\Python\Python312", "$env:LOCALAPPDATA\Programs\Python\Python311") {
        if (Test-Path "$d\python.exe") { $p = Test-PythonExe "$d\python.exe"; if ($p) { return $p } }
    }
    return $null
}

function Install-Python([string]$Version = '3.12.10') {
    $url = "https://www.python.org/ftp/python/$Version/python-$Version-amd64.exe"
    $exe = Join-Path $env:TEMP "python-$Version-amd64.exe"
    Write-Log "Python nenajdeny, stahujem $url"
    Invoke-WebRequest -Uri $url -OutFile $exe -UseBasicParsing
    Write-Log 'Instalujem Python (tichy rezim, pre vsetkych pouzivatelov)'
    $pylog = Join-Path $env:TEMP 'routermon-python-install.log'
    $p = Start-Process -FilePath $exe -ArgumentList '/quiet', '/log', "`"$pylog`"", 'InstallAllUsers=1', 'PrependPath=1', 'Include_test=0', 'Include_launcher=1' -Wait -PassThru
    if ($p.ExitCode -ne 0) {
        # Novsia verzia uz je nainstalovana (napr. v neobvyklom umiestneni)? Pouzijeme ju.
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
        if (Find-Python) { Write-Log 'Instalacia Pythonu nebola potrebna - nasiel sa uz nainstalovany.' 'WARN'; return }
        $tail = ''
        if (Test-Path $pylog) {
            $tail = (Get-ChildItem "$env:TEMP\python-*.log", $pylog -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1 | Get-Content -Tail 25 | Out-String)
            Add-Content -Path $script:LogFile -Value $tail -Encoding UTF8
        }
        throw "Instalacia Pythonu zlyhala (kod $($p.ExitCode)). Posledne riadky logu:`n$tail"
    }
    Remove-Item $exe -Force -ErrorAction SilentlyContinue
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Invoke-Checked([string]$Exe, [string[]]$Args2, [string]$What) {
    Write-Log "$What"
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'   # PS 5.1: stderr z pip nesmie ukoncit skript
    try { & $Exe @Args2 2>&1 | ForEach-Object { Add-Content -Path $script:LogFile -Value "    $_" -Encoding UTF8 } }
    finally { $ErrorActionPreference = $prev }
    if ($LASTEXITCODE -ne 0) { throw "$What zlyhalo (kod $LASTEXITCODE). Detail: $script:LogFile" }
}

function Set-DataAcl([string]$Dir, [bool]$AlsoLocalService = $false) {
    # Iba SYSTEM a Administrators; ostatni nemaju pristup k heslam, kluclom ani databaze.
    # Ak sluzba bezi pod uctom LOCAL SERVICE (kvoli Edge/Chrome), ma pravo zapisu aj tento ucet.
    $grants = @('*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F')
    if ($AlsoLocalService) { $grants += '*S-1-5-19:(OI)(CI)M' }
    & icacls.exe $Dir /inheritance:r /grant:r @grants | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Log 'Nastavenie ACL na datovy adresar zlyhalo' 'WARN' }
}

function Set-FirewallRule([int]$Port) {
    Get-NetFirewallRule -DisplayName $script:FwRule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    # Profil Any (Domain, Private, Public) a ziadne obmedzenie vzdialenej adresy => pristup z celej siete.
    New-NetFirewallRule -DisplayName $script:FwRule -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port `
        -Profile Any -RemoteAddress Any -Description 'Pristup k webovemu rozhraniu ePACS Monitor' | Out-Null
    Write-Log "Firewall: povoleny prichodzi TCP $Port pre vsetky profily a siete" 'OK'
}

function Wait-Health([int]$Port, [int]$TimeoutSec = 60) {
    # Samopodpisany certifikat: povolime ho iba pre tuto lokalnu kontrolu.
    $core = $PSVersionTable.PSVersion.Major -ge 6
    if (-not $core) {
        Add-Type -TypeDefinition 'using System.Net;using System.Security.Cryptography.X509Certificates;public class TrustAll:ICertificatePolicy{public bool CheckValidationResult(ServicePoint s,X509Certificate c,WebRequest r,int p){return true;}}' -ErrorAction SilentlyContinue
        [Net.ServicePointManager]::CertificatePolicy = New-Object TrustAll
    }
    $end = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $end) {
        try {
            if ($core) { $r = Invoke-WebRequest -Uri "https://127.0.0.1:$Port/healthz" -UseBasicParsing -TimeoutSec 5 -SkipCertificateCheck }
            else { $r = Invoke-WebRequest -Uri "https://127.0.0.1:$Port/healthz" -UseBasicParsing -TimeoutSec 5 }
            if ($r.StatusCode -eq 200) { return $true }
        } catch { Start-Sleep -Seconds 2 }
    }
    return $false
}

function Register-RunTask([string]$RunCmd, [string]$Dir, [string]$UserId = 'SYSTEM') {
    Unregister-ScheduledTask -TaskName $script:TaskName -Confirm:$false -ErrorAction SilentlyContinue
    $action = New-ScheduledTaskAction -Execute $RunCmd -WorkingDirectory $Dir
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId $UserId -LogonType ServiceAccount -RunLevel Highest
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $script:TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $set `
        -Description 'ePACS Monitor (supervisor + web + zber)' | Out-Null
}

function Stop-RunTask {
    Stop-ScheduledTask -TaskName $script:TaskName -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    # Zostavajuce procesy z instalacneho adresara (supervisor/server).
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'routermon' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Read-InstallInfo([string]$InstallDir) {
    $f = Join-Path $InstallDir 'install-info.json'
    if (Test-Path $f) { return Get-Content $f -Raw | ConvertFrom-Json }
    return $null
}

function Find-InstalledBrowser {
    foreach ($p in "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
                   "$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe") {
        if (Test-Path $p) { return $p }
    }
    return $null
}


function Grant-ServiceReadAccess([string]$InstallDir) {
    # Sluzba pod uctom LOCAL SERVICE musi precitat aj zakladny Python, na ktory odkazuje venv. Ak je nainstalovany
    # len pre jedneho pouzivatela (C:\Users\...\Python313), LOCAL SERVICE ho nevidi a aplikacia sa nespusti.
    $cfg = Join-Path $InstallDir 'venv\pyvenv.cfg'
    if (-not (Test-Path $cfg)) { return }
    $homeDir = $null
    foreach ($line in (Get-Content $cfg)) { if ($line -match '^\s*home\s*=\s*(.+?)\s*$') { $homeDir = $Matches[1] } }
    if (-not $homeDir -or -not (Test-Path $homeDir)) { return }
    foreach ($d in @($homeDir, $InstallDir)) {
        & icacls.exe $d /grant '*S-1-5-19:(OI)(CI)RX' /T /C /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { Write-Log "Nepodarilo sa nastavit citanie pre LOCAL SERVICE: $d" 'WARN' }
        else { Write-Log "LOCAL SERVICE ma pravo citat: $d" 'OK' }
    }
}

function Show-LogTail([string]$Dir) {
    foreach ($n in 'app.log', 'supervisor.log') {
        $f = Join-Path $Dir "logs\$n"
        if (Test-Path $f) {
            Write-Log "--- poslednych 25 riadkov $n ---" 'WARN'
            Get-Content $f -Tail 25 | ForEach-Object { Write-Log "    $_" 'WARN' }
        }
    }
}
