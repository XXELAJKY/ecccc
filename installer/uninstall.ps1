<# Odinstaluje Router Monitor. Data (databaza, certifikaty, konfiguracia) sa zachovaju, ak nie je zadane -RemoveData. #>
param(
    [string]$InstallDir = (Join-Path $env:ProgramFiles 'RouterMonitor'),
    [switch]$RemoveData,
    [switch]$KeepInstallDir   # pouziva graficky odinstalator (zmaze zvysok sam)
)
. (Join-Path $PSScriptRoot 'common.ps1')
try {
    Assert-Admin
    $info = Read-InstallInfo $InstallDir
    $dataDir = if ($info) { $info.data_dir } else { Join-Path $env:ProgramData 'RouterMonitor' }
    Stop-RunTask
    Unregister-ScheduledTask -TaskName $script:TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Get-NetFirewallRule -DisplayName $script:FwRule -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Log 'Uloha a pravidlo firewallu odstranene' 'OK'
    if ($KeepInstallDir) {
        if ($RemoveData) { Remove-Item $dataDir -Recurse -Force -ErrorAction SilentlyContinue }
        Write-Log 'Hotovo' 'OK'; exit 0
    }
    # Skript sa nachadza v InstallDir, preto zmazanie spustime az po skonceni (z TEMP).
    $tmp = Join-Path $env:TEMP 'routermon-cleanup.cmd'
    $lines = @('@echo off', 'timeout /t 2 /nobreak >nul', "rmdir /s /q ""$InstallDir""")
    if ($RemoveData) { $lines += "rmdir /s /q ""$dataDir""" }
    $lines += 'del "%~f0"'
    $lines | Set-Content -Path $tmp -Encoding ASCII
    Start-Process -FilePath cmd.exe -ArgumentList '/c', $tmp -WindowStyle Hidden
    if ($RemoveData) { Write-Log "Data v $dataDir budu zmazane" 'WARN' } else { Write-Log "Data zachovane v $dataDir" 'OK' }
    exit 0
}
catch { Write-Log $_.Exception.Message 'ERROR'; exit 1 }
