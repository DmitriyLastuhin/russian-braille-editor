# Shared helpers for the beta and release build scripts.
# ASCII only: Windows PowerShell 5.1 reads BOM-less files as ANSI.

function Invoke-GitHubPush {
    param(
        [Parameter(Mandatory = $true)]
        [string[]]$PushArguments,
        [switch]$SetUpstream,
        [int]$Attempts = 3
    )

    $token = ((& gh auth token) -join "`n").Trim()
    if (-not $token) {
        throw 'No GitHub token from gh auth token; push is impossible.'
    }

    $pair = 'x-access-token:' + $token
    $encoded = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($pair))
    $oldEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $env:GIT_CONFIG_COUNT = '1'
    $env:GIT_CONFIG_KEY_0 = 'http.extraHeader'
    $env:GIT_CONFIG_VALUE_0 = "Authorization: Basic $encoded"
    try {
        $pushed = $false
        for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
            $arguments = @('-c', 'http.sslBackend=openssl', 'push')
            if ($SetUpstream) { $arguments += '-u' }
            $arguments += $PushArguments
            # Merge stderr as strings. In Windows PowerShell 5.1 native stderr
            # records can make a successful script report exit code 1.
            & git @arguments 2>&1 | ForEach-Object { Write-Host $_ }
            if ($LASTEXITCODE -eq 0) {
                $pushed = $true
                break
            }
            if ($attempt -lt $Attempts) { Start-Sleep -Seconds 3 }
        }
        if (-not $pushed) {
            throw "git push $($PushArguments -join ' ') failed after $Attempts attempts."
        }
    }
    finally {
        $ErrorActionPreference = $oldEap
        Remove-Item Env:GIT_CONFIG_COUNT -ErrorAction SilentlyContinue
        Remove-Item Env:GIT_CONFIG_KEY_0 -ErrorAction SilentlyContinue
        Remove-Item Env:GIT_CONFIG_VALUE_0 -ErrorAction SilentlyContinue
    }
}
