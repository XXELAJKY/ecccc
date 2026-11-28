<# Zmeni port (a volitelne adresu) a upravi pravidlo firewallu. Pouzitie: set-port.cmd -Port 9443 [-BindAddress 0.0.0.0] #>
param(
    [Parameter(Mandatory = $true)][int]$Port,
    [string]$BindAddress = '',
    [string]$InstallDir = (Join-Path $env:ProgramFiles 'RouterMonitor')
)
. (Join-Path $PSScriptRoot 'common.ps1')
try {
    Assert-Admin
    $info = Read-InstallInfo $InstallDir
    if (-not $info) { throw "Instalacia v $InstallDir nebola najdena." }
    if ($Port -lt 1 -or $Port -gt 65535) { throw "Neplatny port: $Port" }
    Stop-RunTask
    if (-not (Test-PortFree $Port)) { throw "Port $Port uz pouziva: $(Get-PortOwner $Port)" }
    $cfgPath = Join-Path $info.data_dir 'config.json'
    $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
    $cfg.port = $Port
    if ($BindAddress) { $cfg.bind = $BindAddress }
    ($cfg | ConvertTo-Json) | Set-Content -Path $cfgPath -Encoding UTF8
    Set-FirewallRule $Port
    $info.port = $Port
    ($info | ConvertTo-Json) | Set-Content -Path (Join-Path $InstallDir 'install-info.json') -Encoding UTF8
    Start-ScheduledTask -TaskName $script:TaskName
    if (Wait-Health $Port 90) { Write-Log "Aplikacia bezi na porte $Port" 'OK' } else { throw 'Aplikacia po zmene portu neodpoveda (pozri logs\app.log).' }
    exit 0
}
catch { Write-Log $_.Exception.Message 'ERROR'; exit 1 }
