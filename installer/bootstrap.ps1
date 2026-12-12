#requires -Version 5.1
param([switch]$NoLaunch)

# This script is also served as plain text for the one-line PowerShell installer.
function Find-QchipGitHubCli {
    if ($env:QCHIP_GH) {
        if ($env:QCHIP_GH -notmatch '^[A-Za-z]:[\\/]' -or
            [IO.Path]::GetFileName($env:QCHIP_GH) -ine 'gh.exe' -or
            -not (Test-Path -LiteralPath $env:QCHIP_GH -PathType Leaf)) {
            throw 'QCHIP_GH must be the absolute path to gh.exe.'
        }
        return $env:QCHIP_GH
    }
    $command = Get-Command gh.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Source }
    $candidates = @(
        "$env:ProgramFiles\GitHub CLI\gh.exe",
        "$env:LOCALAPPDATA\Programs\GitHub CLI\gh.exe",
        "$env:LOCALAPPDATA\Microsoft\WinGet\Links\gh.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
}

function Assert-QchipPowerMonitorStopped {
    if (Get-Process -Name 'Qchip Power Monitor' -ErrorAction SilentlyContinue) {
        throw 'Qchip Power Monitor is running. Exit the app from the system tray, then run this command again.'
    }
}

function Get-QchipReleaseFile {
    param([string]$Work)
    $repo = 'youchang0908/qchip-power-monitor'
    $endpoint = "repos/$repo/releases/latest"
    $headers = @{ 'User-Agent' = 'Qchip-Power-Monitor-Installer'; Accept = 'application/vnd.github+json' }
    $gh = Find-QchipGitHubCli
    if ($gh) {
        # Use the CLI's credential store. Never echo or pass a token to PowerShell.
        & $gh auth status --hostname github.com *> $null
        if ($LASTEXITCODE -ne 0) { $gh = $null }
    }
    if ($gh) {
        $json = & $gh api --hostname github.com $endpoint
        if ($LASTEXITCODE -ne 0) { throw 'GitHub could not read the release. Check gh auth status and repository access.' }
        $release = ($json -join [Environment]::NewLine) | ConvertFrom-Json
    } else {
        try {
            $release = Invoke-RestMethod -UseBasicParsing -Uri "https://api.github.com/$endpoint" -Headers $headers -TimeoutSec 30
        } catch {
            throw 'Could not read the GitHub release. For private access install GitHub CLI, run gh auth login --hostname github.com, then retry.'
        }
    }
    $tag = $release.tag_name
    if ($release.draft -ne $false -or $release.prerelease -ne $false -or
        $tag -isnot [string] -or $tag -cnotmatch '\Av(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\z') {
        throw 'A stable vX.Y.Z release is required.'
    }
    $version = $tag.Substring(1)
    $name = "Qchip-Power-Monitor-$version-Windows-x64.zip"
    $url = "https://github.com/$repo/releases/download/$tag/$name"
    $matchesByName = @($release.assets | Where-Object { $_.name -ceq $name })
    if ($matchesByName.Count -ne 1) { throw 'A unique Windows x64 ZIP is required.' }
    $asset = $matchesByName[0]
    if ($asset.state -cne 'uploaded' -or $asset.browser_download_url -cne $url -or
        $asset.digest -cnotmatch '\Asha256:[a-f0-9]{64}\z' -or
        [long]$asset.size -le 0 -or [long]$asset.size -gt 192MB) {
        throw 'The release ZIP must be fully uploaded with a GitHub SHA-256 digest and a valid size.'
    }
    $path = Join-Path $Work $name
    Write-Host "Downloading Qchip Power Monitor $version..."
    if ($gh) {
        & $gh release download $tag --repo "github.com/$repo" --pattern $name --dir $Work
        if ($LASTEXITCODE -ne 0) { throw 'GitHub release download failed.' }
    } else {
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $path -Headers @{'User-Agent'=$headers['User-Agent']} -TimeoutSec 180
    }
    if ((Get-Item -LiteralPath $path).Length -ne $asset.size -or
        (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ine $asset.digest.Substring(7)) {
        throw 'Downloaded ZIP size or SHA-256 mismatch.'
    }
    return [PSCustomObject]@{ Path = $path; Version = $version }
}

function Expand-QchipReleaseExe {
    param([string]$Path, [string]$Version, [string]$Work)
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $prefix = "Qchip-Power-Monitor-$Version-Windows-x64/"
    $program = 'Qchip Power Monitor.exe'
    # Keep the bootstrap ASCII for Windows PowerShell's legacy console encodings.
    $instructions = (-join [char[]](0x5b89, 0x88c5, 0x8bf4, 0x660e)) + '.txt'
    $names = @($program, 'Install.cmd', 'Install.ps1', $instructions, 'PACKAGE.json')
    $archive = [IO.Compression.ZipFile]::OpenRead($Path)
    try {
        if ($archive.Entries.Count -ne $names.Count) { throw 'Unexpected ZIP content.' }
        foreach ($name in $names) {
            $entries = @($archive.Entries | Where-Object { $_.FullName -ceq ($prefix + $name) })
            $limit = if ($name -eq $program) { 192MB } else { 256KB }
            if ($entries.Count -ne 1 -or $entries[0].Length -le 0 -or $entries[0].Length -gt $limit) {
                throw "Missing, duplicate or oversized ZIP entry: $name"
            }
        }
        foreach ($name in @('PACKAGE.json', $program)) {
            $entry = $archive.GetEntry($prefix + $name)
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $Work $name), $false)
        }
    } finally { $archive.Dispose() }
    $package = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $Work 'PACKAGE.json') | ConvertFrom-Json
    $exe = Join-Path $Work $program
    if ($package.product -cne 'Qchip Power Monitor' -or $package.version -cne $Version -or
        $package.sha256 -cnotmatch '\A[a-f0-9]{64}\z' -or
        (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ine $package.sha256) {
        throw 'Invalid Power Monitor package identity or EXE checksum.'
    }
    return $package.sha256
}

function Install-QchipPowerRelease {
    param(
        [switch]$NoLaunch,
        [string]$ProgramRoot = (Join-Path $env:LOCALAPPDATA 'Programs\Qchip Power Monitor'),
        [string]$DesktopDir = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
    )
    $ErrorActionPreference = 'Stop'
    if ([Environment]::OSVersion.Platform -ne 'Win32NT' -or -not [Environment]::Is64BitOperatingSystem) {
        throw 'Qchip Power Monitor requires 64-bit Windows.'
    }
    Assert-QchipPowerMonitorStopped
    if (-not $DesktopDir) { throw 'No Windows desktop folder was found.' }
    $program = 'Qchip Power Monitor.exe'
    $root = [IO.Directory]::CreateDirectory($ProgramRoot).FullName
    $work = Join-Path $root ('.download-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work -ErrorAction Stop | Out-Null
    try {
        $release = Get-QchipReleaseFile -Work $work
        $digest = Expand-QchipReleaseExe -Path $release.Path -Version $release.Version -Work $work
        Assert-QchipPowerMonitorStopped
        $folder = Join-Path $root $release.Version
        $installed = Join-Path $folder $program
        [IO.Directory]::CreateDirectory($folder) | Out-Null
        if (-not (Test-Path -LiteralPath $installed)) {
            [IO.File]::Move((Join-Path $work $program), $installed)
        }
        if ((Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash -ine $digest) {
            throw "An existing file has a different SHA-256. Please check $installed"
        }
    } finally {
        $actual = (Resolve-Path -LiteralPath $work).Path
        if ($actual -eq $work -and [IO.Path]::GetDirectoryName($actual) -eq $root -and
            [IO.Path]::GetFileName($actual) -match '\A\.download-[0-9a-f]{32}\z' -and
            -not ((Get-Item -LiteralPath $actual -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Remove-Item -LiteralPath $actual -Recurse -Force
        }
    }
    $link = Join-Path $DesktopDir 'Qchip Power Monitor.lnk'
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $null
    try {
        $shortcut = $shell.CreateShortcut($link)
        if ((Test-Path -LiteralPath $link) -and [IO.Path]::GetFileName($shortcut.TargetPath) -ine $program) {
            throw "The desktop shortcut belongs to another application. Open $installed directly."
        }
        $shortcut.TargetPath = $installed
        $shortcut.Arguments = ''
        $shortcut.WorkingDirectory = $folder
        $shortcut.IconLocation = "$installed,0"
        $shortcut.Description = 'Qchip Power Monitor'
        $shortcut.Save()
    } finally {
        if ($null -ne $shortcut) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shortcut) }
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
    }
    Write-Host "Installed: $installed"
    if (-not $NoLaunch) { Start-Process -FilePath $installed -WorkingDirectory $folder }
}

if ($MyInvocation.InvocationName -ne '.') { Install-QchipPowerRelease -NoLaunch:$NoLaunch }
