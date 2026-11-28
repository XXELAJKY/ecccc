<# Zostavi graficky instalator (dist\RouterMonitor-Setup-<verzia>.exe). Ak chyba Inno Setup, stiahne ho a nainstaluje. #>
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
function Find-Iscc {
    foreach ($d in "${env:ProgramFiles(x86)}\Inno Setup 6", "$env:ProgramFiles\Inno Setup 6", "$env:LOCALAPPDATA\Programs\Inno Setup 6") {
        if (Test-Path "$d\ISCC.exe") { return "$d\ISCC.exe" }
    }
    $c = Get-Command ISCC.exe -ErrorAction SilentlyContinue; if ($c) { return $c.Source }
}
$iscc = Find-Iscc
if (-not $iscc) {
    Write-Host 'Inno Setup nenajdeny - instalujem...'
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if ($winget) { & winget install --id JRSoftware.InnoSetup -e --silent --accept-source-agreements --accept-package-agreements | Out-Host }
    $iscc = Find-Iscc
    if (-not $iscc) {
        $exe = Join-Path $env:TEMP 'innosetup.exe'
        Invoke-WebRequest -Uri 'https://jrsoftware.org/download.php/is.exe' -OutFile $exe -UseBasicParsing
        Start-Process $exe -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/ALLUSERS' -Wait
        $iscc = Find-Iscc
    }
    if (-not $iscc) { throw 'Inno Setup sa nepodarilo nainstalovat.' }
}
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$ver = ((Get-Content (Join-Path $root 'src\routermon\__init__.py') | Select-String '__version__').ToString() -replace '.*"(.+)".*', '$1')
& $iscc "/DAppVersion=$ver" (Join-Path $PSScriptRoot 'RouterMonitor.iss')
if ($LASTEXITCODE -ne 0) { throw "ISCC zlyhal (kod $LASTEXITCODE)" }
Write-Host "Hotovo: $(Join-Path $root "dist\RouterMonitor-Setup-$ver.exe")"
