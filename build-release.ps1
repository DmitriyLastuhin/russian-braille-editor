param(
    [switch]$SkipTests
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location -LiteralPath $root
. (Join-Path $root 'build-helpers.ps1')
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
$repo = 'DmitriyLastuhin/russian-braille-editor'
$branch = (& git branch --show-current).Trim()
if ($branch -ne 'beta') {
    throw "Release must be started from beta, now: $branch"
}

$releaseDir = Join-Path $root 'releases'
New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
$artifactName = "russian-braille-editor-$version.zip"
$zip = Join-Path $releaseDir $artifactName
$checks = Join-Path $releaseDir "SHA256SUMS-$version.txt"
$notes = Join-Path $root 'CHANGELOG.md'
if (-not (Test-Path -LiteralPath $notes)) {
    throw 'CHANGELOG.md not found.'
}

$ErrorActionPreference = 'Continue'
& gh release view $tag --repo $repo *> $null
$releaseExists = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if ($releaseExists) {
    Write-Output "Release $tag is already published: https://github.com/$repo/releases/tag/$tag"
    exit 0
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
$dist = Join-Path $root 'dist\Русский редактор Брайля'
$exe = Join-Path $dist 'Русский редактор Брайля.exe'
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
    & git commit -m "Release $version`: Русский редактор Брайля"
    if ($LASTEXITCODE -ne 0) { throw 'git commit failed.' }
}

$head = (& git rev-parse HEAD).Trim()
$existingTagCommit = (& git rev-parse -q --verify "refs/tags/$tag^{commit}" 2>$null)
$tagExistsNow = ($LASTEXITCODE -eq 0 -and $existingTagCommit)
if ($tagExistsNow) {
    # A previous run may have committed and tagged locally, but failed to
    # push (for example during a network or TLS failure). Reuse that tag only
    # when it points to the current release commit.
    if ($existingTagCommit.Trim() -ne $head) {
        throw "Cannot create tag $tag; it already exists and does not point to HEAD."
    }
    Write-Output "Resuming: local tag $tag already points to $head; reusing it."
} else {
    & git tag -a $tag -m "Русский редактор Брайля / Russian Braille Editor $version"
    if ($LASTEXITCODE -ne 0) { throw "Cannot create tag $tag." }
}

# The helper uses OpenSSL (Schannel on this machine returns SEC_E_NO_CREDENTIALS),
# a temporary Authorization header and up to three attempts per ref.
Invoke-GitHubPush -PushArguments @('origin', 'beta')
Invoke-GitHubPush -PushArguments @('origin', $tag)

$releaseUrl = & gh release create $tag $zip $checks --repo $repo --verify-tag --title "Русский редактор Брайля / Russian Braille Editor $version" --notes-file $notes
if ($LASTEXITCODE -ne 0) { throw 'gh release create failed.' }
Write-Output "Published: $releaseUrl"
exit 0
