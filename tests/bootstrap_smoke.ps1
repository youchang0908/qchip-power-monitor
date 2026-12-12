#requires -Version 5.1
# Offline Windows PowerShell test. The fake CLI serves a local release fixture.
$ErrorActionPreference = 'Stop'
$bootstrap = Join-Path $PSScriptRoot '..\installer\bootstrap.ps1'
$source = Get-Content -LiteralPath $bootstrap -Encoding UTF8 -Raw
if ($source -match '[^\x00-\x7f]') { throw 'The one-line bootstrap must be ASCII-safe.' }
. $bootstrap
$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
$fixtureRoot = Join-Path $tempRoot ('qpm-' + [Guid]::NewGuid().ToString('N').Substring(0, 12))
New-Item -ItemType Directory -Path $fixtureRoot -ErrorAction Stop | Out-Null
$previousCli = $env:QCHIP_GH
$previousFixture = $env:QCHIP_INSTALL_TEST
$script:running = $false
$script:public = $false
$desktop = Join-Path $fixtureRoot 'desktop'
$programs = Join-Path $fixtureRoot 'programs'
$program = 'Qchip Power Monitor.exe'
$tag = 'v1.12.3'
$folderName = 'Qchip-Power-Monitor-1.12.3-Windows-x64'
$archiveName = $folderName + '.zip'
$webUrl = "https://github.com/youchang0908/qchip-power-monitor/releases/download/$tag/$archiveName"
$zipPath = Join-Path $fixtureRoot $archiveName
$metadataPath = Join-Path $fixtureRoot 'release.json'
$installed = Join-Path $programs "1.12.3\$program"
$link = Join-Path $desktop 'Qchip Power Monitor.lnk'

function Get-Process {
    param([string]$Name, $ErrorAction)
    if ($Name -ne 'Qchip Power Monitor') { throw 'Unexpected process lookup' }
    if ($script:running) { return 'fixture' }
}
function Start-Process { throw 'The test must never launch an installed executable.' }
function Invoke-RestMethod {
    param([switch]$UseBasicParsing, $Uri, $Headers, $TimeoutSec)
    if (-not $script:public -or $Uri -cne 'https://api.github.com/repos/youchang0908/qchip-power-monitor/releases/latest') {
        throw 'Unexpected public metadata request'
    }
    Get-Content -Raw -Encoding UTF8 -LiteralPath $metadataPath | ConvertFrom-Json
}
function Invoke-WebRequest {
    param([switch]$UseBasicParsing, $Uri, $OutFile, $Headers, $TimeoutSec)
    if (-not $script:public -or $Uri -cne $webUrl) { throw 'Unexpected public download' }
    [IO.File]::Copy($zipPath, $OutFile)
}
function New-QchipFixture {
    param([string]$Case)
    $staging = Join-Path $fixtureRoot $folderName
    [IO.Directory]::CreateDirectory($staging) | Out-Null
    $fakeProgram = Join-Path $staging $program
    [IO.File]::WriteAllText($fakeProgram, 'Power Monitor fixture')
    $hash = (Get-FileHash -LiteralPath $fakeProgram).Hash.ToLowerInvariant()
    $package = @{ product='Qchip Power Monitor'; version='1.12.3'; sha256=$hash }
    if ($Case -eq 'exe') { $package.sha256 = '0' * 64 }
    $package | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $staging 'PACKAGE.json') -Encoding UTF8
    $instructions = (-join [char[]](0x5b89, 0x88c5, 0x8bf4, 0x660e)) + '.txt'
    foreach ($file in @('Install.cmd', 'Install.ps1', $instructions)) {
        [IO.File]::WriteAllText((Join-Path $staging $file), 'This file must never be executed.')
    }
    if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath }
    $zip = [IO.Compression.ZipFile]::Open($zipPath, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in (Get-ChildItem -LiteralPath $staging -File)) {
            $entry = "$folderName/$($file.Name)"
            if ($Case -eq 'traversal' -and $file.Name -eq 'Install.cmd') { $entry = '../Install.cmd' }
            [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $file.FullName, $entry) | Out-Null
        }
    } finally { $zip.Dispose() }
    $asset = @{
        name=$archiveName; size=(Get-Item -LiteralPath $zipPath).Length; state='uploaded'
        digest=('sha256:' + (Get-FileHash -LiteralPath $zipPath).Hash.ToLowerInvariant())
        browser_download_url=$webUrl
    }
    $release = @{ tag_name=$tag; draft=$false; prerelease=$false; assets=@($asset) }
    switch ($Case) {
        'private-draft' { $release.draft = $true }
        'preview' { $release.prerelease = $true }
        'tag' { $release.tag_name = 'v01.12.3' }
        'incomplete' { $asset.state = 'starter' }
        'duplicate' { $release.assets = @($asset, $asset) }
        'url' { $asset.browser_download_url = 'https://example.invalid/invalid' }
        'abc' { $asset.digest = 'sha256:' + ('0' * 64) }
        'bytes' { $asset.size += 1 }
    }
    [IO.File]::WriteAllText($metadataPath, ($release | ConvertTo-Json -Depth 4))
}

function Invoke-QchipFixtureInstall {
    Install-QchipPowerRelease -NoLaunch -ProgramRoot $programs -DesktopDir $desktop
}

try {
    [IO.Directory]::CreateDirectory($desktop) | Out-Null
    $env:QCHIP_INSTALL_TEST = $fixtureRoot
    $env:QCHIP_GH = Join-Path $fixtureRoot 'gh.exe'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    Add-Type -AssemblyName System.IO.Compression
    $fakeCli = @'
using System;
using System.IO;
class FixtureCli {
    static int Main(string[] args) {
        string testDir = Environment.GetEnvironmentVariable("QCHIP_INSTALL_TEST");
        if (String.IsNullOrEmpty(testDir)) return 3;
        if (String.Join(" ", args) == "auth status --hostname github.com") return 0;
        if (String.Join(" ", args) == "api --hostname github.com repos/youchang0908/qchip-power-monitor/releases/latest") {
            Console.Write(File.ReadAllText(Path.Combine(testDir, "release.json")));
            return 0;
        }
        if (args.Length == 9 && String.Join(" ", args, 0, 8) ==
            "release download v1.12.3 --repo github.com/youchang0908/qchip-power-monitor --pattern Qchip-Power-Monitor-1.12.3-Windows-x64.zip --dir") {
            File.Copy(Path.Combine(testDir, args[6]), Path.Combine(args[8], args[6]));
            return 0;
        }
        return 4;
    }
}
'@
    Add-Type -TypeDefinition $fakeCli -Language CSharp -OutputAssembly $env:QCHIP_GH -OutputType ConsoleApplication
    foreach ($case in @('private-draft','preview','tag','incomplete','duplicate','url','abc','bytes','traversal','exe','running')) {
        New-QchipFixture $case
        $script:running = $case -eq 'running'
        $rejected = $false
        try { Invoke-QchipFixtureInstall } catch { $rejected = $true }
        if (-not $rejected -or (Test-Path -LiteralPath $installed) -or (Test-Path -LiteralPath $link)) {
            throw "Bootstrap did not reject case $case"
        }
    }
    $script:running = $false
    New-QchipFixture 'valid'
    Invoke-QchipFixtureInstall
    Invoke-QchipFixtureInstall
    $shell = New-Object -ComObject WScript.Shell
    try {
        $shortcut = $shell.CreateShortcut($link)
        if ($shortcut.TargetPath -ine $installed) { throw 'Incorrect desktop shortcut' }
    } finally {
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shortcut)
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
    }
    if ([IO.File]::ReadAllText($installed) -ne 'Power Monitor fixture') { throw 'Wrong executable installed' }
    $script:public = $true
    function Find-QchipGitHubCli { return $null }
    Invoke-QchipFixtureInstall
    [IO.File]::WriteAllText($installed, 'preserve this file')
    $conflict = $false
    try { Invoke-QchipFixtureInstall } catch { $conflict = $_.Exception.Message -match 'different SHA-256' }
    if (-not $conflict -or [IO.File]::ReadAllText($installed) -cne 'preserve this file') {
        throw 'Conflicting installation was not preserved'
    }
    if (Get-ChildItem -Force -LiteralPath $programs -Filter '.download-*') { throw 'Unexpected leftover staging files' }
    Write-Output 'Bootstrap passed private and public fixtures, repeat install, shortcut, process guard, checksums and archive validation.'
} finally {
    $env:QCHIP_GH = $previousCli
    $env:QCHIP_INSTALL_TEST = $previousFixture
    $actual = (Resolve-Path -LiteralPath $fixtureRoot).Path
    if ($actual -eq $fixtureRoot -and [IO.Path]::GetDirectoryName($actual) -eq $tempRoot -and
        [IO.Path]::GetFileName($actual) -match '\Aqpm-[0-9a-f]{12}\z') {
        Remove-Item -LiteralPath $actual -Recurse -Force
    }
}
