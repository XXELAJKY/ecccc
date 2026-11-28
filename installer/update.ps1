<# Aktualizuje aplikaciu zo zdrojov v tomto repozitari (po git pull). Konfiguracia, data a certifikat zostanu. #>
param([string]$InstallDir = (Join-Path $env:ProgramFiles 'RouterMonitor'))
. (Join-Path $PSScriptRoot 'common.ps1')
try {
    Assert-Admin
    $info = Read-InstallInfo $InstallDir
    if (-not $info) { throw "Instalacia v $InstallDir nebola najdena. Pouzite install.cmd." }
    $repo = Split-Path -Parent $PSScriptRoot
    $app = Join-Path $InstallDir 'app'
    $vpy = Join-Path $InstallDir 'venv\Scripts\python.exe'
    Stop-RunTask
    Remove-Item $app -Recurse -Force
    New-Item -ItemType Directory -Force -Path $app | Out-Null
    foreach ($item in 'src', 'pyproject.toml', 'requirements.txt', 'config.example.json', 'README.md') {
        $s = Join-Path $repo $item
        if (Test-Path $s) { Copy-Item $s -Destination $app -Recurse -Force }
    }
    Invoke-Checked $vpy @('-m', 'pip', 'install', '--quiet', '-r', (Join-Path $app 'requirements.txt')) 'Aktualizujem zavislosti'
    Invoke-Checked $vpy @('-m', 'pip', 'install', '--quiet', '--no-deps', '--force-reinstall', $app) 'Aktualizujem aplikaciu'
    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $info.data_dir 'browsers'
    $cfgJ = Get-Content (Join-Path $info.data_dir 'config.json') -Raw | ConvertFrom-Json
    if (-not $cfgJ.browser_executable) { Invoke-Checked $vpy @('-m', 'playwright', 'install', 'chromium') 'Kontrolujem prehliadac Chromium' }
    Copy-Item (Join-Path $repo 'installer') -Destination $InstallDir -Recurse -Force
    Start-ScheduledTask -TaskName $script:TaskName
    if (Wait-Health ([int]$info.port) 90) { Write-Log 'Aktualizacia hotova, aplikacia bezi.' 'OK' } else { throw 'Po aktualizacii aplikacia neodpoveda (pozri logs\app.log).' }
    exit 0
}
catch { Write-Log $_.Exception.Message 'ERROR'; exit 1 }
