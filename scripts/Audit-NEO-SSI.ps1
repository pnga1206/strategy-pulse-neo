[CmdletBinding()]
param([Parameter(Mandatory, Position=0)][string]$Date)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) { $python = 'python.exe' }
Push-Location -LiteralPath $root
try {
    & $python -X utf8 -B -m src.data.audit_eod_overlap --date $Date
    if ($LASTEXITCODE -ne 0) { throw "NEO/SSI audit exited with code $LASTEXITCODE." }
} finally {
    Pop-Location
}
