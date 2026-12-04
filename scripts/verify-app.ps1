param(
    [string]$Python
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $Python) {
    $Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    Write-Error 'Python was not found. Run start-app.bat once or pass -Python with a configured Python executable.'
}
$Python = (Resolve-Path -LiteralPath $Python).Path

Push-Location -LiteralPath $ProjectRoot
try {
    Write-Host 'Verifying worker overlap, shared cooldowns, and restart recovery...'
    & $Python -m unittest discover -s backend/tests -p test_parallel_checks.py -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host 'Verifying the read-only Diagnostics view and safe crawl logs...'
    & $Python -m unittest discover -s backend/tests -p test_web.py -k test_diagnostics -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host 'Verification passed. Tests used temporary databases and simulated responses.'
} finally {
    Pop-Location
}
