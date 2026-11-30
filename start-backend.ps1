$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Join-Path $PSScriptRoot 'backend')

# A copied venv contains absolute paths from the machine that created it.
$candidates = @(
    (Join-Path $PSScriptRoot '.venv_clean/Scripts/python.exe'),
    (Join-Path $PSScriptRoot 'backend/.venv/Scripts/python.exe')
)
$runtime = $null
foreach ($candidate in $candidates) {
    if (Test-Path -LiteralPath $candidate) {
        try {
            & $candidate -c 'import fastapi, uvicorn, sqlalchemy, cryptography, groq' 2>$null
        } catch {
            continue
        }
        if ($LASTEXITCODE -eq 0) {
            $runtime = $candidate
            break
        }
    }
}
if (-not $runtime) {
    throw 'Create a local environment from the project root: py -3.11 -m venv .venv_clean; then .\.venv_clean\Scripts\python.exe -m pip install -r backend\requirements.txt. Keep backend/.env and backend/data.'
}
$env:PATH = (Split-Path -Parent $runtime) + ';' + $env:PATH
# On Windows, Uvicorn reload mode selects SelectorEventLoop, which cannot run
# asyncio subprocesses used by Ruff, repository context and Docker validation.
& $runtime -m uvicorn app.main:app --host 127.0.0.1 --port 8000
exit $LASTEXITCODE
