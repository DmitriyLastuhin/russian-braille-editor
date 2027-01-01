param(
    [switch]$SkipPush,
    [switch]$SkipTests
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location -LiteralPath $root
. (Join-Path $root 'build-helpers.ps1')
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) {
    throw 'Не найден .venv. Сначала создайте окружение и установите зависимости по README.'
}

$versionFile = Join-Path $root 'version.properties'
$beta = 0
if (Test-Path -LiteralPath $versionFile) {
    foreach ($line in Get-Content -LiteralPath $versionFile -Encoding UTF8) {
        if ($line -match '^\s*betaNumber\s*=\s*(\d+)') { $beta = [int]$Matches[1] }
    }
}
$next = $beta + 1
$slug = 'russian-braille-editor'
$artifactName = "$slug-beta-$next.zip"
Write-Output "Сборка беты ${next}: $artifactName"

$env:TMP = Join-Path $root '.tmp'
$env:TEMP = $env:TMP
New-Item -ItemType Directory -Force -Path $env:TMP | Out-Null
$env:PYTHONUTF8 = '1'

if (-not $SkipTests) {
    & $py -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw 'Тесты не прошли — бета не собрана.' }
}

& $py -m PyInstaller --noconfirm --clean 'brf_converter.spec'
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller завершился с ошибкой.' }

$dist = Join-Path $root 'dist\Русский редактор Брайля'
$exe = Join-Path $dist 'Русский редактор Брайля.exe'
$louis = Join-Path $dist '_internal\tools\liblouis\bin\lou_translate.exe'
$table = Join-Path $dist '_internal\tools\liblouis\share\liblouis\tables\ru-litbrl.ctb'
if (-not ((Test-Path -LiteralPath $exe) -and (Test-Path -LiteralPath $louis) -and (Test-Path -LiteralPath $table))) {
    throw 'В готовом комплекте отсутствуют EXE или компоненты liblouis.'
}

$betas = Join-Path $root 'betas'
New-Item -ItemType Directory -Force -Path $betas | Out-Null
$zip = Join-Path $betas $artifactName
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -LiteralPath $dist -DestinationPath $zip -CompressionLevel Optimal
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
$sums = Join-Path $betas "SHA256SUMS-beta-$next.txt"
Set-Content -LiteralPath $sums -Value "$hash *$artifactName" -Encoding ASCII
Write-Output "Сохранено: $zip"
Write-Output "SHA-256: $hash"

Set-Content -LiteralPath $versionFile -Value "betaNumber=$next" -Encoding ASCII

# Expected non-zero exits from git/gh are handled explicitly below.
$ErrorActionPreference = 'Continue'

if (-not (Test-Path -LiteralPath (Join-Path $root '.git'))) {
    git init
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось инициализировать git.' }
    git checkout -b beta
    git config user.name 'DmitriyLastuhin'
    git config user.email 'DmitriyLastuhin@users.noreply.github.com'
}
$branch = (& git branch --show-current).Trim()
if ($branch -ne 'beta') {
    throw "Релизная сборка должна запускаться из ветки beta, сейчас: $branch"
}

$remote = & git remote get-url origin 2>$null
if ($LASTEXITCODE -ne 0 -or -not $remote) {
    $repo = "DmitriyLastuhin/$slug"
    & gh repo view $repo *> $null
    if ($LASTEXITCODE -ne 0) {
        & gh repo create $repo --public --source $root --remote origin --description 'Русский редактор Брайля / Russian Braille Editor — документы в русский BRL и BRF, проверка и правка текста'
        if ($LASTEXITCODE -ne 0) { throw 'Не удалось создать репозиторий GitHub.' }
    } else {
        git remote add origin "https://github.com/$repo.git"
    }
}

git add -A
git commit -m "Бета ${next}: Русский редактор Брайля" 2>$null
if ($LASTEXITCODE -ne 0) {
    # An unchanged tree is acceptable for a repeat verification build.
    $dirty = & git status --porcelain
    if ($dirty) { throw 'Не удалось создать коммит.' }
}

if (-not $SkipPush) {
    # Системный Schannel на этой машине не отдаёт учётные данные
    # (SEC_E_NO_CREDENTIALS); общий помощник использует OpenSSL и повторы.
    Invoke-GitHubPush -PushArguments @('origin', 'beta') -SetUpstream
}

if ($SkipPush) {
    Write-Output "Готово. Бета ${next} собрана; push пропущен (-SkipPush)."
} else {
    Write-Output "Готово. Бета ${next} собрана и отправлена в origin/beta."
}
# Явный успешный код: иначе предупреждения git в stderr могут
# складываться в ложный exit code 1 после успешной выкладки.
exit 0
