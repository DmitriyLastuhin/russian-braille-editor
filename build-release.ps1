param(
    [switch]$SkipTests
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location -LiteralPath $root
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) {
    throw 'No .venv. Install dependencies first.'
}

$project = Get-Content -LiteralPath (Join-Path $root 'pyproject.toml') -Raw -Encoding UTF8
if ($project -notmatch '(?m)^\s*version\s*=\s*"([^"]+)"\s*$') {
    throw 'Version not found in pyproject.toml.'
}
$version = $Matches[1]
$init = Get-Content -LiteralPath (Join-Path $root 'src\brf_converter\__init__.py') -Raw -Encoding UTF8
if ($init -notmatch ('__version__\s*=\s*"' + [regex]::Escape($version) + '"')) {
    throw 'Versions in pyproject.toml and __init__.py do not match.'
}

$tag = "v$version"
$repo = 'DmitriyLastuhin/brf-converter'
$branch = (& git branch --show-current).Trim()
if ($branch -ne 'beta') {
    throw "Release must be started from beta, now: $branch"
}

$releaseDir = Join-Path $root 'releases'
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
$artifactName = "brf-converter-$version.zip"
$zip = Join-Path $releaseDir $artifactName
$checks = Join-Path $releaseDir "SHA256SUMS-$version.txt"
$notes = Join-Path $root 'CHANGELOG.md'
if (-not (Test-Path -LiteralPath $notes)) {
    throw 'CHANGELOG.md not found.'
}

$ErrorActionPreference = 'Continue'
$existingTag = (& git rev-parse -q --verify "refs/tags/$tag" 2>$null)
$tagExists = ($LASTEXITCODE -eq 0 -and $existingTag)
& gh release view $tag --repo $repo *> $null
$releaseExists = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if ($releaseExists) {
    throw "Release $tag already exists."
}
if ($tagExists) {
    throw "Tag $tag already exists. Remove the unpublished tag before rerunning."
}

$env:TMP = Join-Path $root '.tmp'
$env:TEMP = $env:TMP
New-Item -ItemType Directory -Force -Path $env:TMP | Out-Null
$env:PYTHONUTF8 = '1'

if (-not $SkipTests) {
    & $py -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed; release not built.' }
}

& $py -m PyInstaller --noconfirm --clean 'brf_converter.spec'
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
$dist = Join-Path $root 'dist\BRF Converter'
$exe = Join-Path $dist 'BRF Converter.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    throw 'Built EXE not found.'
}

if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -LiteralPath $dist -DestinationPath $zip -CompressionLevel Optimal
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
Set-Content -LiteralPath $checks -Value "$hash *$artifactName" -Encoding ASCII
Write-Output "Release artifact: $zip"
Write-Output "SHA-256: $hash"

$ErrorActionPreference = 'Continue'
& git add -A
if ($LASTEXITCODE -ne 0) { throw 'git add failed.' }
$dirty = & git status --porcelain
if ($dirty) {
    & git commit -m "Release $version`: BRF Converter"
    if ($LASTEXITCODE -ne 0) { throw 'git commit failed.' }
}
& git tag -a $tag -m "BRF Converter $version"
if ($LASTEXITCODE -ne 0) { throw "Cannot create tag $tag." }

$token = (& gh auth token).Trim()
if (-not $token) { throw 'No gh auth token.' }
$pair = 'x-access-token:' + $token
$encoded = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($pair))
$env:GIT_CONFIG_COUNT = '1'
$env:GIT_CONFIG_KEY_0 = 'http.extraHeader'
$env:GIT_CONFIG_VALUE_0 = "Authorization: Basic $encoded"
try {
    $pushed = $false
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        & git push origin beta
        if ($LASTEXITCODE -eq 0) { $pushed = $true; break }
        Start-Sleep -Seconds 3
    }
    if (-not $pushed) { throw 'git push origin beta failed.' }
    $tagPushed = $false
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        & git push origin $tag
        if ($LASTEXITCODE -eq 0) { $tagPushed = $true; break }
        Start-Sleep -Seconds 3
    }
    if (-not $tagPushed) { throw "git push origin $tag failed." }
} finally {
    Remove-Item Env:GIT_CONFIG_COUNT -ErrorAction SilentlyContinue
    Remove-Item Env:GIT_CONFIG_KEY_0 -ErrorAction SilentlyContinue
    Remove-Item Env:GIT_CONFIG_VALUE_0 -ErrorAction SilentlyContinue
}

$releaseUrl = & gh release create $tag $zip $checks --repo $repo --verify-tag --title "BRF Converter $version" --notes-file $notes
if ($LASTEXITCODE -ne 0) { throw 'gh release create failed.' }
Write-Output "Published: $releaseUrl"
