#requires -Version 5.1
$ErrorActionPreference = 'Stop'

function Install-QchipPowerMonitor {
    param(
        [Parameter(Mandatory)][string]$PackageDir,
        [Parameter(Mandatory)][string]$ProgramRoot,
        [Parameter(Mandatory)][string]$DesktopDir
    )

    $programName = 'Qchip Power Monitor.exe'
    $package = Get-Content -Raw -LiteralPath (Join-Path $PackageDir 'PACKAGE.json') | ConvertFrom-Json
    if ($package.product -ne 'Qchip Power Monitor' -or $package.version -notmatch '^\d+\.\d+\.\d+$' -or $package.sha256 -notmatch '^[0-9a-f]{64}$') {
        throw 'Package metadata is invalid. Extract the full ZIP again.'
    }
    $source = Join-Path $PackageDir $programName
    if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -ne $package.sha256) {
        throw 'The application checksum is incorrect. Download or sync the full ZIP again.'
    }

    $installDir = Join-Path $ProgramRoot $package.version
    [IO.Directory]::CreateDirectory($installDir) | Out-Null
    $installed = Join-Path $installDir $programName
    if (Test-Path -LiteralPath $installed) {
        if ((Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash -ne $package.sha256) {
            throw "A different file already exists at $installed. It has been left in place."
        }
    } else {
        $copy = Join-Path $installDir ('.install-' + [Guid]::NewGuid().ToString('N') + '.tmp')
        try {
            [IO.File]::Copy($source, $copy)
            if ((Get-FileHash -LiteralPath $copy -Algorithm SHA256).Hash -ne $package.sha256) {
                throw 'The installed copy did not pass verification.'
            }
            [IO.File]::Move($copy, $installed)
        } finally {
            if (Test-Path -LiteralPath $copy) { Remove-Item -LiteralPath $copy }
        }
    }

    $shortcutPath = Join-Path $DesktopDir 'Qchip Power Monitor.lnk'
    $shell = New-Object -ComObject WScript.Shell
    try {
        $shortcut = $shell.CreateShortcut($shortcutPath)
        if ((Test-Path -LiteralPath $shortcutPath) -and [IO.Path]::GetFileName($shortcut.TargetPath) -ne $programName) {
            throw "The Desktop shortcut $shortcutPath points to another application. Open $installed directly."
        }
        $shortcut.TargetPath = $installed
        $shortcut.Arguments = ''
        $shortcut.WorkingDirectory = $installDir
        $shortcut.IconLocation = "$installed,0"
        $shortcut.Description = 'Qchip Power Monitor'
        $shortcut.Save()
    } finally {
        if ($null -ne $shortcut) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shortcut) }
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
    }
    return $installed
}

if ($MyInvocation.InvocationName -ne '.') {
    try {
        $desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
        if (-not $desktop) { throw 'Windows did not return a Desktop folder for this user.' }
        $installed = Install-QchipPowerMonitor -PackageDir $PSScriptRoot `
            -ProgramRoot (Join-Path $env:LOCALAPPDATA 'Programs\Qchip Power Monitor') -DesktopDir $desktop
        Write-Host "Installed: $installed"
        Write-Host 'Open Qchip Power Monitor from the Desktop.'
    } catch {
        Write-Host $_.Exception.Message -ForegroundColor Red
        exit 1
    }
}
