param([string]$BuildPython = (Join-Path $PSScriptRoot '.venv\Scripts\python.exe'))
$ErrorActionPreference='Stop'
if (-not $PSBoundParameters.ContainsKey('BuildPython') -and -not (Test-Path -LiteralPath $BuildPython)) {
    $BuildPython = Join-Path $env:LOCALAPPDATA 'QchipTEC\build-py39\Scripts\python.exe'
}
Push-Location -LiteralPath $PSScriptRoot
try{
 $taskVersion = & $BuildPython -c 'from model import VERSION; print(VERSION)'
 if($LASTEXITCODE -ne 0 -or $taskVersion -notmatch '^\d+\.\d+\.\d+$'){throw 'Version lookup failed'}
 $taskRelease=Join-Path $PSScriptRoot ('release\desktop_'+$taskVersion)
 if(Test-Path -LiteralPath $taskRelease){throw 'Immutable release already exists; use a new version.'}
 & node build.mjs
 if($LASTEXITCODE -ne 0){throw 'Frontend build failed'}
 & $BuildPython freeze.py
 if($LASTEXITCODE -ne 0){throw 'Source freeze failed'}
 & $BuildPython -m PyInstaller --noconfirm --workpath (Join-Path $env:LOCALAPPDATA ('QchipPowerMonitor\build-'+$taskVersion)) --distpath $taskRelease (Join-Path $taskRelease 'PowerMonitor.spec')
 if($LASTEXITCODE -ne 0){throw 'Packaging failed'}
 Get-FileHash -LiteralPath (Join-Path $taskRelease 'Qchip Power Monitor.exe')
}finally{Pop-Location}
