#requires -Version 7.2
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $OutputDirectory,
    [string] $Revision = 'HEAD'
)
$ErrorActionPreference = 'Stop'
function Invoke-DesktopDocker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "Docker $($args[0]) failed ($LASTEXITCODE)." }
}
$root = (git rev-parse --show-toplevel).Trim()
$commit = (git rev-parse --verify "$Revision^{commit}").Trim()
if ($commit -notmatch '^[0-9a-f]{40}$') { throw 'Expected a committed source tree.' }
if ((Invoke-DesktopDocker info --format '{{.OSType}}') -ne 'linux') { throw 'Use Linux containers.' }
$target = (New-Item -ItemType Directory -Force -Path $OutputDirectory).FullName
$stage = Join-Path $target ("build-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $stage | Out-Null
# Only committed app/server sources enter the build context. Local secrets and books
# must be excluded even if a developer accidentally changes a dockerignore file.
try {
    $archive = Join-Path $stage 'source.zip'
    & git -C $root archive --format=zip "--output=$archive" $commit app server
    if ($LASTEXITCODE -ne 0) { throw 'Failed to export sources.' }
    [IO.Compression.ZipFile]::ExtractToDirectory($archive, $stage)
    foreach ($tree in @('app', 'server')) {
        $folder = Join-Path $stage $tree
        $unexpected = Get-ChildItem -LiteralPath $folder -Force -Recurse |
            Where-Object { ($_.Name -match '^\.env($|\.)' -and $_.Name -notin @('.env.example', '.env.preview')) -or
                $_.Name -in @('.local', '.docker-data', '.test-artifacts') -or $_.Name -match '\.(?:pem|pfx|key|sqlite3?|db)$' }
        if ($unexpected) { throw 'Unexpected private file in the desktop source tree.' }
    }
    $tag = $commit.Substring(0, 12)
    $images = [ordered]@{}
    foreach ($item in @('server', 'frontend', 'postgres', 'redis')) {
        $name = "moshu-desktop/${item}:$tag"
        if ($item -eq 'server') {
            Invoke-DesktopDocker build --platform linux/amd64 --provenance=false -t $name (Join-Path $stage 'server')
        } elseif ($item -eq 'frontend') {
            Invoke-DesktopDocker build --platform linux/amd64 --provenance=false -t $name --build-arg VITE_API_BASE=/api --build-arg VITE_USE_MOCK=false (Join-Path $stage 'app')
        } else {
            $base = if ($item -eq 'postgres') { 'pgvector/pgvector:pg16' } else { 'redis:7-alpine' }
            & docker image inspect $base *> $null
            if ($LASTEXITCODE -ne 0) { Invoke-DesktopDocker pull --platform linux/amd64 $base }
            Invoke-DesktopDocker tag $base $name
        }
        $platform = Invoke-DesktopDocker image inspect --format '{{.Os}}/{{.Architecture}}' $name
        if ($platform -ne 'linux/amd64') { throw "Unexpected architecture for $name." }
        $images[$item] = (Invoke-DesktopDocker image inspect --format '{{.Id}}' $name).Trim()
    }
    $tar = Join-Path $stage 'images.tar'
    $names = $images.Keys | ForEach-Object { "moshu-desktop/${_}:$tag" }
    Invoke-DesktopDocker image save --output $tar @names
    $packed = Join-Path $target 'images.tar.gz'
    $inputFile = [IO.File]::OpenRead($tar)
    try {
        $outputFile = [IO.File]::Create($packed)
        try {
            $gzip = [IO.Compression.GZipStream]::new($outputFile, [IO.Compression.CompressionLevel]::Fastest)
            try { $inputFile.CopyTo($gzip) } finally { $gzip.Dispose() }
        } finally { $outputFile.Dispose() }
    } finally { $inputFile.Dispose() }
    [ordered]@{
        Revision = $tag
        Commit = $commit
        Images = $images
        Sha256 = (Get-FileHash -LiteralPath $packed -Algorithm SHA256).Hash
    } | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $target 'manifest.json') -Encoding utf8NoBOM
    Write-Output "Verified desktop images for $tag"
} finally {
    $actual = (Resolve-Path -LiteralPath $stage).Path
    if ((Split-Path -Parent $actual) -eq $target -and (Split-Path -Leaf $actual) -match '^build-[a-f0-9]{32}$') {
        Remove-Item -LiteralPath $actual -Recurse -Force
    }
}
