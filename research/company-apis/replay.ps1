param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('oracle', 'amazon', 'jpmorgan', 'goldman_sachs', 'amex', 'walmart')]
    [string]$Company,

    [ValidateSet('search', 'detail')]
    [string]$Stage = 'search'
)

# Replay the small, verified public request. No account cookies or tokens required.
$ErrorActionPreference = 'Stop'
$catalog = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'requests.json') -Raw |
    ConvertFrom-Json
$request = $catalog.$Company.$Stage
$curlArgs = @('--silent', '--show-error', '--fail-with-body', '--max-time', '45',
    '--header', 'Accept: application/json')
$temporaryBody = $null

try {
    if ($request.method -eq 'GET') {
        $curlArgs += '--get'
        foreach ($entry in $request.params.PSObject.Properties) {
            $curlArgs += @('--data-urlencode', "$($entry.Name)=$($entry.Value)")
        }
    } else {
        $bodyPath = Join-Path $PSScriptRoot $request.body_file
        if ($Company -eq 'walmart' -and $Stage -eq 'search') {
            $body = Get-Content -LiteralPath $bodyPath -Raw | ConvertFrom-Json
            $body.variables.chatRequest.thread_id = 'S-' +
                [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() + '-' +
                [guid]::NewGuid().ToString()
            $temporaryBody = [IO.Path]::GetTempFileName()
            [IO.File]::WriteAllText($temporaryBody, ($body | ConvertTo-Json -Depth 30),
                [Text.UTF8Encoding]::new($false))
            $bodyPath = $temporaryBody
        }
        $curlArgs += @('--header', 'Content-Type: application/json',
            '--data-binary', "@$bodyPath")
    }
    $curlArgs += $request.url
    & curl.exe @curlArgs
    if ($LASTEXITCODE -ne 0) {
        throw "curl failed with exit code $LASTEXITCODE"
    }
} finally {
    if ($temporaryBody) {
        Remove-Item -LiteralPath $temporaryBody -Force
    }
}

# HTTP 200 can still contain GraphQL errors: inspect errors and expected data paths.
