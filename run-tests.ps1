param([switch]$Offline)
$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$python = Join-Path $projectRoot '.venv_clean/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = Join-Path $projectRoot 'backend/.venv/Scripts/python.exe'
}
if (-not (Test-Path -LiteralPath $python)) { throw 'Create the documented Python environment first.' }
$results = Join-Path $projectRoot 'evaluation/results'
New-Item -ItemType Directory -Path $results -Force | Out-Null
$backendReport = Join-Path $results 'backend-junit.xml'
$frontendReport = Join-Path $results 'frontend-junit.xml'
$liveReport = Join-Path $results 'live-evaluation.json'
foreach ($report in @($backendReport, $frontendReport, $liveReport)) {
    if (Test-Path -LiteralPath $report) { Remove-Item -LiteralPath $report }
}
$env:PATH = (Split-Path -Parent $python) + ';' + $env:PATH
# The standalone benchmark below measures live AI separately from oracle tests.
Remove-Item Env:RUN_LIVE_EVAL -ErrorAction SilentlyContinue
$record = @{ started_at = [DateTimeOffset]::UtcNow.ToString('o'); offline = [bool]$Offline }
Push-Location (Join-Path $projectRoot 'backend')
try {
    & $python -m pytest tests -q --junitxml $backendReport
    $record.backend_exit = $LASTEXITCODE
} finally { Pop-Location }
Push-Location (Join-Path $projectRoot 'frontend')
try {
    & npm.cmd test -- --reporter=default --reporter=junit "--outputFile.junit=$frontendReport"
    $record.frontend_exit = $LASTEXITCODE
    & npm.cmd run lint
    $record.lint_exit = $LASTEXITCODE
} finally { Pop-Location }
Push-Location $projectRoot
try {
    if ($Offline) {
        & $python -u evaluation/run_live.py --output $liveReport --offline
    } else {
        Write-Host 'Running real Groq evaluation on 30 synthetic PRs using existing private credentials; provider usage may be billable.'
        & $python -u evaluation/run_live.py --output $liveReport
    }
    $record.live_exit = $LASTEXITCODE
    $record.initial_live_exit = $record.live_exit
    if (-not $Offline -and $record.live_exit -ne 0 -and (Test-Path -LiteralPath $liveReport)) {
        $liveState = Get-Content -LiteralPath $liveReport -Raw | ConvertFrom-Json
        if (@($liveState.rows | Where-Object { $_.status -eq 'failed' -and $_.http_status -eq 429 }).Count -gt 0) {
            Write-Host 'Cooling down for 60 seconds, then retrying only HTTP 429 cases once. Original attempts and all scoring rules are preserved.'
            Start-Sleep -Seconds 60
            & $python -u evaluation/run_live.py --output $liveReport --resume-rate-limited --delay 10
            $record.live_exit = $LASTEXITCODE
        }
    }
    $record.finished_at = [DateTimeOffset]::UtcNow.ToString('o')
    $record | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $results 'run-metadata.json') -Encoding UTF8
    & $python evaluation/sanitize_results.py
    if ($LASTEXITCODE -ne 0) { throw 'Evaluation sanitization failed.' }
    & $python evaluation/write_report.py
    $reportExit = $LASTEXITCODE
} finally { Pop-Location }
if ($record.backend_exit -ne 0 -or $record.frontend_exit -ne 0 -or $record.lint_exit -ne 0 -or $record.live_exit -ne 0 -or $reportExit -ne 0) { exit 1 }
Write-Host 'Tests completed. Read TEST_CASES.md and EVALUATION_REPORT.md for actual results and limitations.'
exit 0
