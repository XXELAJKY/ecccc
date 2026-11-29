<#
.SYNOPSIS
  Instalator ePACS Monitor pre Windows (Server 2019/2022/2025, Windows 10/11).
.DESCRIPTION
  Skontroluje prostredie a chybajuce casti si stiahne a nastavi: Python, virtualne prostredie, zavislosti,
  prehliadac Chromium pre zber, datovy adresar s obmedzenymi pravami, konfiguraciu, databazu, administratora,
  samopodpisany certifikat, vynimku firewallu a spustanie pri starte systemu (planovana uloha, ucet SYSTEM).
.EXAMPLE
  install.cmd -Hostname monitor.example.local -Port 8448
.EXAMPLE
  install.cmd -NonInteractive -AdminPassword 'Dlhe-heslo-123'
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:ProgramFiles 'RouterMonitor'),
    [string]$DataDir = (Join-Path $env:ProgramData 'RouterMonitor'),
    [string]$Hostname = '',
    [string]$BindAddress = '0.0.0.0',
    [int]$Port = 0,
    [string]$AdminUser = 'admin',
    [string]$AdminPassword = '',
    [switch]$NonInteractive,
    [switch]$SkipFirewall,
    [switch]$SkipBrowser,
    [string]$BrowserExecutable = '',   # vlastny prehliadac (Edge/Chrome), ak sa Chromium nema stahovat
    [switch]$NoStart
)
. (Join-Path $PSScriptRoot 'common.ps1')

try {
    Set-Content -Path $script:LogFile -Value '' -Encoding UTF8
    Assert-Admin
    if (-not $AdminPassword -and $env:ROUTERMON_ADMIN_PASSWORD) { $AdminPassword = $env:ROUTERMON_ADMIN_PASSWORD; $env:ROUTERMON_ADMIN_PASSWORD = '' }
    Write-Log "ePACS Monitor - instalacia (log: $script:LogFile)"

    $repo = Split-Path -Parent $PSScriptRoot
    if (-not (Test-Path (Join-Path $repo 'src\routermon'))) { throw "Nenasiel som zdrojove subory aplikacie v $repo" }

    # ---- 1) vstupy ---------------------------------------------------------------------------
    if (-not $Hostname) {
        $def = $env:COMPUTERNAME
        try { $def = [System.Net.Dns]::GetHostEntry($env:COMPUTERNAME).HostName } catch { }
        if ($NonInteractive) { $Hostname = $def } else {
            $in = Read-Host "Nazov servera (DNS meno, pod ktorym sa bude pristupovat) [$def]"
            $Hostname = if ($in) { $in } else { $def }
        }
    }
    if ($Port -le 0) {
        if ($NonInteractive) { $Port = 8448 } else {
            $in = Read-Host 'Port HTTPS [8448]'
            $Port = if ($in) { [int]$in } else { 8448 }
        }
    }
    if ($Port -lt 1 -or $Port -gt 65535) { throw "Neplatny port: $Port" }
    if (-not $NonInteractive -and $PSBoundParameters.ContainsKey('BindAddress') -eq $false) {
        $in = Read-Host 'Adresa, na ktorej pocuvat (0.0.0.0 = vsetky sietove rozhrania) [0.0.0.0]'
        if ($in) { $BindAddress = $in }
    }
    Write-Log "Nastavenie: server=$Hostname, adresa=$BindAddress, port=$Port, install=$InstallDir, data=$DataDir"

    # ---- 2) kontrola prostredia ----------------------------------------------------------------
    $existing = Read-InstallInfo $InstallDir
    if ($existing) {
        Write-Log 'Najdena predchadzajuca instalacia - zastavujem ju (data sa zachovaju).' 'WARN'
        Stop-RunTask
    }
    if (-not (Test-PortFree $Port)) { throw "Port $Port uz pouziva proces: $(Get-PortOwner $Port). Zvolte iny port (-Port)." }
    Write-Log "Port $Port je volny" 'OK'

    $python = Find-Python
    if (-not $python) { Install-Python; $python = Find-Python }
    if (-not $python) { throw 'Python 3.11+ sa nepodarilo nainstalovat. Nainstalujte ho rucne z python.org a spustite instalator znova.' }
    Write-Log "Python: $python" 'OK'

    # ---- 3) subory aplikacie -------------------------------------------------------------------
    New-Item -ItemType Directory -Force -Path $InstallDir, $DataDir | Out-Null
    $app = Join-Path $InstallDir 'app'
    if (Test-Path $app) { Remove-Item $app -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $app | Out-Null
    foreach ($item in 'src', 'pyproject.toml', 'requirements.txt', 'config.example.json', 'README.md') {
        $s = Join-Path $repo $item
        if (Test-Path $s) { Copy-Item $s -Destination $app -Recurse -Force }
    }
    Get-ChildItem $app -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    Copy-Item (Join-Path $repo 'installer') -Destination $InstallDir -Recurse -Force

    # ---- 4) virtualne prostredie a zavislosti --------------------------------------------------
    $venv = Join-Path $InstallDir 'venv'
    $vpy = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path $vpy)) { Invoke-Checked $python @('-m', 'venv', $venv) 'Vytvaram virtualne prostredie' }
    Invoke-Checked $vpy @('-m', 'pip', 'install', '--upgrade', '--quiet', 'pip') 'Aktualizujem pip'
    Invoke-Checked $vpy @('-m', 'pip', 'install', '--quiet', '-r', (Join-Path $app 'requirements.txt')) 'Instalujem zavislosti'
    Invoke-Checked $vpy @('-m', 'pip', 'install', '--quiet', '--no-deps', '--force-reinstall', $app) 'Instalujem aplikaciu'

    $browsers = Join-Path $DataDir 'browsers'
    $browserExe = $BrowserExecutable
    if (-not $SkipBrowser -and -not $browserExe) {
        $env:PLAYWRIGHT_BROWSERS_PATH = $browsers
        $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        & $vpy -m playwright install chromium 2>&1 | ForEach-Object { Add-Content -Path $script:LogFile -Value "    $_" -Encoding UTF8 }
        $pwOk = ($LASTEXITCODE -eq 0) -and [bool](Get-ChildItem $browsers -Directory -Filter 'chromium*' -ErrorAction SilentlyContinue)
        $ErrorActionPreference = $prev
        if ($pwOk) { Write-Log 'Chromium nainstalovany' 'OK' }
        else {
            Write-Log 'Chromium sa nepodarilo stiahnut (siet/proxy?) - hladam nainstalovany Edge alebo Chrome' 'WARN'
            $browserExe = Find-InstalledBrowser
            if (-not $browserExe) { throw 'Chromium sa nepodarilo stiahnut a v systeme sa nenasiel Microsoft Edge ani Google Chrome. Povolte pristup na cdn.playwright.dev alebo nainstalujte Edge/Chrome a spustite instalator znova.' }
            Write-Log "Pouzijem existujuci prehliadac: $browserExe" 'OK'
        }
    }

    # ---- 5) konfiguracia, databaza, admin, certifikat ------------------------------------------
    $cfgPath = Join-Path $DataDir 'config.json'
    $env:ROUTERMON_CONFIG = $cfgPath
    if (-not (Test-Path $cfgPath)) {
        $cfgObj = [ordered]@{ data_dir = $DataDir; bind = $BindAddress; port = $Port; hostname = $Hostname; driver = 'playwright'; browsers_path = $browsers }
        ($cfgObj | ConvertTo-Json) | Set-Content -Path $cfgPath -Encoding UTF8
    }
    if ($browserExe) {
        $j = Get-Content $cfgPath -Raw | ConvertFrom-Json
        $j | Add-Member -NotePropertyName browser_executable -NotePropertyValue $browserExe -Force
        ($j | ConvertTo-Json) | Set-Content -Path $cfgPath -Encoding UTF8
    }
    Invoke-Checked $vpy @('-m', 'routermon.cli', '--config', $cfgPath, 'init', '--hostname', $Hostname, '--port', "$Port", '--bind', $BindAddress) 'Inicializujem databazu a certifikat'

    $creds = $null
    $adminArgs = @('-m', 'routermon.cli', '--config', $cfgPath, 'admin', '--username', $AdminUser)
    $hasAdmin = $false
    if ($existing) { $hasAdmin = $true }
    if (-not $hasAdmin -or $AdminPassword) {
        if ($AdminPassword) { $adminArgs += @('--password', $AdminPassword) }
        $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        $out = & $vpy @adminArgs 2>&1
        $ErrorActionPreference = $prev
        if ($LASTEXITCODE -ne 0) { throw "Vytvorenie administratora zlyhalo: $out" }
        $creds = ($out | Where-Object { $_ -match '^ADMIN_PASSWORD=' }) -replace '^ADMIN_PASSWORD=', ''
    }
    # Edge a Chrome pod uctom SYSTEM nefunguju (koncia kodom 1002); sluzba preto pri nich bezi ako LOCAL SERVICE.
    # Chromium stiahnuty Playwrightom funguje aj pod SYSTEM.
    $cfgNow = Get-Content $cfgPath -Raw | ConvertFrom-Json
    $useSystemBrowser = [bool]$cfgNow.browser_executable
    $runAs = if ($useSystemBrowser) { 'NT AUTHORITY\LOCAL SERVICE' } else { 'SYSTEM' }
    Set-DataAcl $DataDir $useSystemBrowser
    if ($useSystemBrowser) { Grant-ServiceReadAccess $InstallDir }

    # ---- 6) spustac, firewall, uloha -----------------------------------------------------------
    $runCmd = Join-Path $InstallDir 'run.cmd'
    @(
        '@echo off',
        "set ROUTERMON_CONFIG=$cfgPath",
        "set PLAYWRIGHT_BROWSERS_PATH=$browsers",
        "cd /d ""$InstallDir""",
        """$vpy"" -m routermon.supervisor >> ""$DataDir\logs\supervisor.log"" 2>&1"
    ) | Set-Content -Path $runCmd -Encoding ASCII
    New-Item -ItemType Directory -Force -Path (Join-Path $DataDir 'logs') | Out-Null
    # Pomocny prikaz na ovladanie z konzoly (reset hesla, rucny zber...).
    @(
        '@echo off',
        "set ROUTERMON_CONFIG=$cfgPath",
        "set PLAYWRIGHT_BROWSERS_PATH=$browsers",
        """$vpy"" -m routermon.cli %*"
    ) | Set-Content -Path (Join-Path $InstallDir 'rmctl.cmd') -Encoding ASCII

    @{ install_dir = $InstallDir; data_dir = $DataDir; port = $Port; python = $python; version = ((Get-Content (Join-Path $app 'src\routermon\__init__.py') | Select-String '__version__').ToString() -replace '.*"(.+)".*', '$1') } |
        ConvertTo-Json | Set-Content -Path (Join-Path $InstallDir 'install-info.json') -Encoding UTF8

    if ($SkipFirewall) { Write-Log 'Firewall preskoceny (-SkipFirewall)' 'WARN' } else { Set-FirewallRule $Port }
    Register-RunTask $runCmd $InstallDir $runAs
    Write-Log "Naplanovana uloha '$script:TaskName' (spusta sa pri starte systemu, ucet $runAs, automaticky restart)" 'OK'

    if (-not $NoStart) {
        Start-ScheduledTask -TaskName $script:TaskName
        Write-Log 'Spustam sluzbu...'
        if (Wait-Health $Port 90) { Write-Log "Aplikacia odpoveda na https://127.0.0.1:$Port/healthz" 'OK' }
        else { Show-LogTail $DataDir; throw "Aplikacia neodpoveda. Pozri $DataDir\logs\app.log a $DataDir\logs\supervisor.log" }
    }

    Write-Host ''
    Write-Host '==================== HOTOVO ====================' -ForegroundColor Green
    Write-Host "Adresa:        https://${Hostname}:$Port/"
    Write-Host "Z tohto PC:    https://localhost:$Port/"
    if ($creds) {
        Write-Host "Administrator: $AdminUser"
        Write-Host "Heslo:         $creds" -ForegroundColor Yellow
        Write-Host '(Heslo si zapiste a po prvom prihlaseni ho zmente. Nikde inde sa neulozi.)'
    }
    Write-Host 'Certifikat je spociatku samopodpisany - prehliadac zobrazi varovanie, vlastny certifikat nahrate v Nastavenia > Server a certifikat.'
    Write-Host "Ovladanie:     rmctl.cmd v $InstallDir  |  zmena portu: installer\set-port.cmd  |  aktualizacia: installer\update.cmd"
    exit 0
}
catch {
    Write-Log $_.Exception.Message 'ERROR'
    exit 1
}
