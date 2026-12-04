$ErrorActionPreference = 'Stop'

# Match this checkout's interpreter and web module, never every Python process
# or whichever unrelated program happens to own port 8000.
$projectRoot = Split-Path -Parent $PSScriptRoot
$appPython = [IO.Path]::GetFullPath((Join-Path $projectRoot '.venv\Scripts\python.exe'))
$webModule = '(?:^|\s)-m\s+"?jobcrawler\.web"?(?=\s|$)'

function Test-AppProcess($process) {
    return ($null -ne $process -and
        $process.ExecutablePath -ieq $appPython -and
        $process.CommandLine -match $webModule)
}

try {
    $appProcesses = @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
        Where-Object { Test-AppProcess $_ })

    if ($appProcesses.Count -eq 0) {
        Write-Host 'No running Job Scout app was found for this project.'
        Write-Host 'An app started outside this project environment must be stopped in its own terminal.'
        exit 0
    }

    foreach ($appProcess in $appProcesses) {
        # Recheck identity immediately before termination in case it exited.
        $current = Get-CimInstance Win32_Process -Filter "ProcessId = $($appProcess.ProcessId)"
        if (-not (Test-AppProcess $current)) { continue }

        # Windows virtual environments launch a child Python process; stop the
        # tree so its web server and scheduler cannot remain running.
        & "$env:SystemRoot\System32\taskkill.exe" /PID $current.ProcessId /T /F
        if ($LASTEXITCODE -ne 0) {
            throw "Could not stop app process $($current.ProcessId). Use Ctrl+C in its startup terminal."
        }
    }

    Write-Host 'Job Scout and its scheduled checks have stopped.'
    Write-Host 'Saved jobs, applied status, and alert settings are unchanged.'
    Write-Host 'Enabled schedules resume the next time you start the app.'
    exit 0
}
catch {
    Write-Host "Could not stop Job Scout: $($_.Exception.Message)"
    exit 1
}
