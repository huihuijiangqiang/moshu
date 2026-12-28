#requires -Version 7.2
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^v\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$')]
    [string] $Version,
    [string] $Revision = 'HEAD',
    [string] $ImageDirectory,
    [string] $OutputDirectory = '.release-artifacts',
    [string] $MakeNsis = 'makensis.exe',
    [string] $Dotnet = 'dotnet.exe'
)
$ErrorActionPreference = 'Stop'
if (!$IsWindows) { throw 'Run this stage on Windows x64.' }
$root = (git rev-parse --show-toplevel).Trim()
$commit = (git rev-parse --verify "$Revision^{commit}").Trim()
if ($commit -notmatch '^[0-9a-f]{40}$') { throw 'Expected a committed revision.' }
$compiler = (Get-Command $MakeNsis -CommandType Application).Source
$sdk = (Get-Command $Dotnet -CommandType Application).Source
$dest = (New-Item -ItemType Directory -Force -Path $OutputDirectory).FullName
$stage = Join-Path $dest ('windows-' + [guid]::NewGuid().ToString('N'))
$stem = "Moshu-$Version-windows-x64"
$installer = Join-Path $dest "$stem-setup.exe"
$portable = Join-Path $dest "$stem.zip"
$sums = Join-Path $dest 'SHA256SUMS.txt'
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    $archive = Join-Path $stage 'source.zip'
    & git -C $root archive --format=zip "--output=$archive" $commit launcher scripts/build-desktop-images.ps1 LICENSE
    if ($LASTEXITCODE -ne 0) { throw 'Failed to export launcher sources.' }
    [IO.Compression.ZipFile]::ExtractToDirectory($archive, $stage)
    if (!$ImageDirectory) {
        $ImageDirectory = Join-Path $stage 'images'
        & (Join-Path $stage 'scripts/build-desktop-images.ps1') -Revision $commit -OutputDirectory $ImageDirectory
    }

    $manifestFile = Join-Path $ImageDirectory 'manifest.json'
    $manifest = Get-Content -Raw -LiteralPath $manifestFile | ConvertFrom-Json
    if ($manifest.Commit -cne $commit -or $manifest.Revision -cne $commit.Substring(0, 12)) {
        throw 'The offline services must be built from the same commit as the launcher.'
    }
    $publish = Join-Path $stage 'publish'
    $launcher = Join-Path $stage 'launcher'
    & $sdk publish (Join-Path $launcher 'Moshu.Launcher.csproj') -c Release -r win-x64 --self-contained true -o $publish "-p:Version=$($Version.Substring(1))" "-p:SourceRevisionId=$commit"
    if ($LASTEXITCODE -ne 0) { throw 'Failed to build the launcher.' }

    # Whitelist the five files of the portable release. No working copy or local state.
    $bundle = Join-Path $stage 'bundle'
    New-Item -ItemType Directory -Path $bundle | Out-Null
    Copy-Item -LiteralPath (Join-Path $publish 'Moshu.exe'), (Join-Path $launcher 'desktop.compose.yml'),
        (Join-Path $ImageDirectory 'images.tar.gz'), $manifestFile -Destination $bundle
    Copy-Item -LiteralPath (Join-Path $stage 'LICENSE') -Destination (Join-Path $bundle 'LICENSE.txt')
    $check = Start-Process -FilePath (Join-Path $bundle 'Moshu.exe') -ArgumentList '--quiet --verify-bundle' -WindowStyle Hidden -PassThru -Wait
    if ($check.ExitCode -ne 0) { throw 'Desktop integrity check failed.' }
    $setup = Join-Path $stage "$stem-setup.exe"
    $zip = Join-Path $stage "$stem.zip"
    & $compiler /INPUTCHARSET UTF8 /V2 "/DBUNDLE=$bundle" "/DVERSION=$Version" "/DOUTPUT_FILE=$setup" (Join-Path $launcher 'installer.nsi')
    if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $setup)) { throw 'Failed to create Windows installer.' }
    [IO.Compression.ZipFile]::CreateFromDirectory($bundle, $zip, [IO.Compression.CompressionLevel]::NoCompression, $false)
    $hashes = foreach ($item in @($setup, $zip)) {
        $hash = (Get-FileHash -LiteralPath $item -Algorithm SHA256).Hash.ToLowerInvariant()
        "$hash  $([IO.Path]::GetFileName($item))"
    }
    Move-Item -LiteralPath $setup -Destination $installer -Force
    Move-Item -LiteralPath $zip -Destination $portable -Force
    $hashes | Set-Content -LiteralPath $sums -Encoding ascii
    $hashes
} finally {
    $actual = (Resolve-Path -LiteralPath $stage).Path
    if ((Split-Path -Parent $actual) -eq $dest -and (Split-Path -Leaf $actual) -match '^windows-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $actual -Recurse -Force
    }
}
