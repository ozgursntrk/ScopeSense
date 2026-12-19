$ErrorActionPreference = 'Stop'
$py = Join-Path $env:LOCALAPPDATA 'ScopeSense\venv\Scripts\python.exe'
Push-Location (Join-Path $PSScriptRoot '..')
try {
    & $py -m ruff check .
    if ($LASTEXITCODE) {throw 'Lint failed'}
    & $py manage.py check
    if ($LASTEXITCODE) {throw 'Django checks failed'}
    & $py manage.py test --noinput
    if ($LASTEXITCODE) {throw 'Tests failed'}
} finally {
    Pop-Location
}
